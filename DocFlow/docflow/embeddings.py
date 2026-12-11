"""Local, optional section embeddings and similarity ranking."""
import math
import re
import threading
import time
from collections import Counter
from functools import lru_cache
from .word import text as word_text

MODEL = 'Qwen/Qwen3-Embedding-0.6B'
REVISION = '97b0c614be4d77ee51c0cef4e5f07c00f9eb65b3'
MODEL_VERSION = MODEL + '@' + REVISION + ':quotes-512-v2'
MAX_LENGTH = 2048
CHUNK_TOKENS = 512
OVERLAP = 80
BATCH_SIZE = 2
_model = None
_lock = threading.Lock()
_encoding_lock = threading.RLock()
_tokenizer_lock = threading.RLock()

@lru_cache(maxsize=1)
def tokenizer():
    from transformers import AutoTokenizer
    return AutoTokenizer.from_pretrained(MODEL, revision=REVISION, local_files_only=True, trust_remote_code=False)

def model():
    global _model
    with _lock:
        if _model is None:
            try:
                import torch
                from sentence_transformers import SentenceTransformer
                gpu = torch.cuda.is_available()
                encoder = SentenceTransformer(MODEL, revision=REVISION, local_files_only=True,
                    trust_remote_code=False, device='cuda' if gpu else 'cpu',
                    model_kwargs={'torch_dtype': torch.float16 if gpu else torch.float32,
                                  'attn_implementation': 'sdpa'})
                encoder.max_seq_length = MAX_LENGTH
                if encoder.get_sentence_embedding_dimension()!=1024:
                    raise RuntimeError('Ожидался 1024-мерный эмбеддинг Qwen.')
                _model = ('sentence-transformers', encoder)
            except Exception as exc:
                raise RuntimeError('Локальная Qwen3-Embedding-0.6B недоступна. Установите модель по README.') from exc
        return _model

def token_offsets(value):
    try:
        with _tokenizer_lock:
            return tokenizer()(value, add_special_tokens=False, truncation=False,
                               return_offsets_mapping=True)['offset_mapping']
    except (OSError, ImportError, RuntimeError):
        # Keep lexical search usable without installed neural assets. Words and signs stand in for
        # tokens, so a window never starts or ends inside a word.
        return [m.span() for m in re.finditer(r'\w+|[^\w\s]', value)]

def token_windows(value, limit=CHUNK_TOKENS, overlap=OVERLAP):
    offsets = token_offsets(value)
    start = 0
    while start < len(offsets):
        stop = min(start+limit, len(offsets))
        if stop < len(offsets):
            lower = offsets[start+max(1,limit//2)-1][1]
            endings = list(re.finditer(r'[.!?][»”\")]*\s+|\n', value[lower:offsets[stop-1][1]]))
            if endings:
                boundary = lower+endings[-1].end()
                while stop > start+1 and offsets[stop-1][1] > boundary:
                    stop -= 1
        yield offsets[start][0], offsets[stop-1][1]
        if stop == len(offsets):
            break
        start = max(start+1, stop-min(overlap, (stop-start)//2))

def encode(texts, query=False):
    """Use Qwen's own pooling/prompt; split and pool oversized inputs explicitly."""
    import numpy as np
    encoder = model()[1]
    prompt = encoder.prompts.get('query','') if query else ''
    budget = MAX_LENGTH-len(token_offsets(prompt))-8
    if budget < 1:
        raise RuntimeError('Инструкция поиска превышает окно модели.')
    pieces, owners = [], []
    for owner,value in enumerate(texts):
        parts = [value[a:b] for a,b in token_windows(value, budget, 0)] or ['']
        pieces.extend(parts)
        owners.extend([owner]*len(parts))
    grouped = [[] for _ in texts]
    with _encoding_lock:
        for start in range(0,len(pieces),BATCH_SIZE):
            kwargs = dict(normalize_embeddings=True, convert_to_numpy=True, show_progress_bar=False,
                          batch_size=BATCH_SIZE)
            if query:
                kwargs['prompt_name'] = 'query'
            else:
                kwargs['prompt'] = ''
            batch=encoder.encode(pieces[start:start+BATCH_SIZE], **kwargs)
            for owner,vector in zip(owners[start:start+BATCH_SIZE],batch):
                grouped[owner].append(vector)
    outputs=[]
    for parts in grouped:
        vector = np.asarray(parts,dtype=np.float32).mean(axis=0)
        norm = np.linalg.norm(vector)
        if not np.isfinite(vector).all() or not np.isfinite(norm) or norm <= 0:
            raise RuntimeError('Модель вернула некорректный эмбеддинг.')
        outputs.append((vector/norm).tolist())
    return outputs

def embed_document(doc, progress=None):
    def report(phase, done=0, total=0, eta_seconds=None):
        if progress:
            progress(dict(phase=phase, done=done, total=total, eta_seconds=eta_seconds))
    report('loading')
    model()
    report('preparing')
    chunks, sections = [], []
    for index, heading in enumerate(doc.headers):
        title = heading['text'].strip()
        if title:
            chunks.append(title)
            sections.append(-index - 1)
        body = '\n'.join(item.value if item.kind == 'text' else ' '.join(word_text(node) for node in item.value) for item in doc.groups[index])
        for start,end in token_windows(body):
            chunk = body[start:end].strip()
            if chunk:
                chunks.append(chunk)
                sections.append(index)
    if not chunks:
        report('done')
        return []
    vectors = []
    report('encoding', 0, len(chunks))
    started = time.monotonic()
    for start in range(0, len(chunks), BATCH_SIZE):
        current = chunks[start:start + BATCH_SIZE]
        batch=[None]*len(current)
        for query in (True,False):
            indices=[i for i in range(len(current)) if (sections[start+i]<0)==query]
            if indices:
                for i,vector in zip(indices,encode([current[i] for i in indices],query=query)):
                    batch[i]=vector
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
