"""Local, optional section embeddings and similarity ranking."""
import math
import re
import threading
import time
from collections import Counter
from functools import lru_cache
from pathlib import Path
from .word import text as word_text

MODEL = 'sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2'
REVISION = 'e8f8c211226b894fcb81acc59f3b34ba3efd5f42'
MODEL_VERSION = MODEL + '@' + REVISION + ':body-v2'
MAX_LENGTH = 128
_model = None
_lock = threading.Lock()

def model():
    global _model
    with _lock:
        if _model is None:
            try:
                from huggingface_hub import hf_hub_download
                from tokenizers import Tokenizer
                import onnxruntime as ort
                files = {name: hf_hub_download(MODEL, name, revision=REVISION, local_files_only=True)
                         for name in ('tokenizer.json', 'onnx/model.onnx')}
                tokenizer = Tokenizer.from_file(files['tokenizer.json'])
                tokenizer.enable_padding(pad_id=tokenizer.token_to_id('<pad>'), pad_token='<pad>')
                _model = (tokenizer, ort.InferenceSession(files['onnx/model.onnx'], providers=['CPUExecutionProvider']))
            except Exception:
                try:
                    from huggingface_hub import hf_hub_download
                    from sentence_transformers import SentenceTransformer
                    weights = hf_hub_download(MODEL, 'model.safetensors', revision=REVISION, local_files_only=True)
                    _model = ('sentence-transformers', SentenceTransformer(str(Path(weights).parent), local_files_only=True, device='cpu'))
                except Exception as exc:
                    raise RuntimeError('Локальная модель не установлена. Следуйте инструкции в README.') from exc
        return _model

def encode_onnx(session, tokenizer, chunks):
    import numpy as np
    encoded = tokenizer.encode_batch(chunks)
    fields = {'input_ids': 'ids', 'attention_mask': 'attention_mask', 'token_type_ids': 'type_ids'}
    feeds = {entry.name: np.asarray([getattr(row, fields[entry.name]) for row in encoded], dtype=np.int64)
             for entry in session.get_inputs()}
    tokens = session.run(None, feeds)[0]
    mask = np.asarray([row.attention_mask for row in encoded], dtype=np.float32)[..., None]
    pooled = (tokens * mask).sum(axis=1) / mask.sum(axis=1)
    return pooled / np.maximum(np.linalg.norm(pooled, axis=1, keepdims=True), 1e-12)

def embed_document(doc, progress=None):
    def report(phase, done=0, total=0, eta_seconds=None):
        if progress:
            progress(dict(phase=phase, done=done, total=total, eta_seconds=eta_seconds))
    report('loading')
    backend = model()
    report('preparing')
    chunks, sections = [], []
    for index, heading in enumerate(doc.headers):
        title = heading['text'].strip()
        if title:
            chunks.append(title)
            sections.append(-index - 1)
        body = '\n'.join(item.value if item.kind == 'text' else ' '.join(word_text(node) for node in item.value) for item in doc.groups[index])
        tokenizer = backend[1].tokenizer if backend[0] == 'sentence-transformers' else backend[0]
        encoded = tokenizer.encode(body, add_special_tokens=False)
        ids = encoded.ids if hasattr(encoded, 'ids') else encoded
        for start in range(0, len(ids), MAX_LENGTH - 2):
            chunk = tokenizer.decode(ids[start:start + MAX_LENGTH - 2], skip_special_tokens=True).strip()
            if chunk:
                chunks.append(chunk)
                sections.append(index)
    if not chunks:
        report('done')
        return []
    vectors = []
    report('encoding', 0, len(chunks))
    started = time.monotonic()
    for start in range(0, len(chunks), 32):
        current = chunks[start:start + 32]
        if backend[0] == 'sentence-transformers':
            batch = backend[1].encode(current, normalize_embeddings=True, convert_to_numpy=True)
        else:
            tokenizer, session = backend
            batch = encode_onnx(session, tokenizer, current)
        vectors.extend(batch)
        done = len(vectors)
        remaining = (time.monotonic() - started) / done * (len(chunks) - done)
        report('encoding', done, len(chunks), round(remaining))
    return [(section, [float(x) for x in vector]) for section, vector in zip(sections, vectors)]

def similarities(sources, target):
    """Calculate the best similarity for every source/template section pair."""
    grouped = {}
    for section, vector in target:
        grouped.setdefault(section, []).append(vector)
    scores = {}
    for source, sections in sources.items():
        for head, vector in sections:
            for target_head, vectors in grouped.items():
                if not vector or any(len(vector) != len(v) for v in vectors):
                    raise ValueError('Несовместимые эмбеддинги; повторите индексацию.')
                score = max(sum(a*b for a, b in zip(vector, v)) for v in vectors)
                if not math.isfinite(score):
                    raise ValueError('Некорректные эмбеддинги; повторите индексацию.')
                key = (target_head, source, head)
                scores[key] = max(score, scores.get(key, -1.0))
    return scores

@lru_cache(maxsize=1)
def russian_morphology():
    import pymorphy3
    return pymorphy3.MorphAnalyzer()

@lru_cache(maxsize=20000)
def russian_lemma(word):
    return russian_morphology().parse(word)[0].normal_form

def lexical_tokens(text):
    stopwords = {'а', 'в', 'во', 'для', 'до', 'и', 'из', 'к', 'на', 'о', 'об', 'от', 'по', 'при', 'с', 'со', 'у', 'за', 'или'}
    tokens = re.findall(r'[^\W_]+(?:[-_./][^\W_]+)*', text, re.UNICODE)
    return [russian_lemma(token.casefold()) if re.fullmatch('[а-яё]+', token.casefold()) and not token.isupper() else token.casefold()
            for token in tokens if token.casefold() not in stopwords]

def lexical_scores(sources, target):
    """Cosine TF-IDF on complete source sections and template headings."""
    keys = [(source, i) for source, doc in sources.items() for i in range(len(doc.headers))]
    texts = [' '.join(item.value if item.kind == 'text' else ' '.join(word_text(node) for node in item.value) for item in sources[source].groups[i]) for source, i in keys]
    texts += [h['text'] for h in target.headers]
    counts = [Counter(lexical_tokens(text)) for text in texts]
    frequency = Counter(token for doc in counts for token in doc)
    vectors = []
    for doc in counts:
        weights = {token: (1 + math.log(count)) * (1 + math.log((1 + len(counts)) / (1 + frequency[token]))) for token, count in doc.items()}
        norm = math.sqrt(sum(weight * weight for weight in weights.values()))
        vectors.append({token: weight / norm for token, weight in weights.items()} if norm else {})
    result = {}
    for n, (source, head) in enumerate(keys):
        for target_head, vector in enumerate(vectors[len(keys):]):
            result[(target_head, source, head)] = sum(weight * vector.get(token, 0) for token, weight in vectors[n].items())
    return result

def combined_scores(sources, target, lexical):
    semantic = similarities(sources, target)
    return {key: .7 * score + .3 * lexical.get(key, 0) for key, score in semantic.items()}

def rank(sources, target, limit=3, scores=None):
    """Rank source sections by the best chunk similarity for each target section."""
    if scores is None: scores = similarities(sources, target)
    result = []
    for target_head in sorted({key[0] for key in scores}):
        candidates = [(score, source, head) for (t, source, head), score in scores.items() if t == target_head]
        for score, source, head in sorted(candidates, key=lambda x: (-x[0], x[1], x[2]))[:limit]:
            result.append(dict(source=source, head=head, target=target_head, score=round(score, 4)))
    return result

def rank_sources(sources, target, limit=3, scores=None):
    """Rank template sections by the best similarity for each source section."""
    if scores is None: scores = similarities(sources, target)
    result = []
    for source, head in sorted({(key[1], key[2]) for key in scores}):
        candidates = [(score, target_head) for (target_head, candidate_source, candidate_head), score in scores.items() if candidate_source == source and candidate_head == head]
        for score, target_head in sorted(candidates, key=lambda x: (-x[0], x[1]))[:limit]:
            result.append(dict(source=source, head=head, target=target_head, score=round(score, 4)))
    return result

def scores_for(sources, target, pairs, scores=None):
    """Return similarities only for the links the caller already has."""
    targets, source_index = {}, {}
    for section, vector in target:
        targets.setdefault(section, []).append(vector)
    for source, sections in sources.items():
        for head, vector in sections:
            source_index.setdefault(source, {}).setdefault(head, []).append(vector)
    result = []
    for source, head, target_head in pairs:
        if scores is not None:
            score = scores.get((target_head, source, head))
            if score is not None:
                result.append(dict(source=source, head=head, target=target_head, score=round(score, 4)))
            continue
        left, right = source_index.get(source, {}).get(head), targets.get(target_head)
        if not left or not right:
            continue
        if any(not a or not b or len(a) != len(b) for a in left for b in right):
            raise ValueError('Несовместимые эмбеддинги; повторите индексацию.')
        score = max(sum(a*b for a, b in zip(left_vector, right_vector)) for left_vector in left for right_vector in right)
        if not math.isfinite(score):
            raise ValueError('Некорректные эмбеддинги; повторите индексацию.')
        result.append(dict(source=source, head=head, target=target_head, score=round(score, 4)))
    return result
