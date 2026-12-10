import time
import os
import threading
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, mock, skipUnless

from fastapi.testclient import TestClient
from docflow import embeddings
from docflow.server import app_factory

EX = Path(__file__).resolve().parents[1] / 'examples'

class FakeTokenizer:
    def encode(self, text, add_special_tokens=False):
        from types import SimpleNamespace
        return SimpleNamespace(ids=list(range(len(text.split()))))
    def decode(self, tokens, skip_special_tokens=True): return ' '.join(map(str, tokens))

class EmbeddingTests(TestCase):
    def test_russian_word_forms_stopwords_and_identifiers(self):
        from types import SimpleNamespace as NS
        source = NS(headers=[{'text': 'Раздел'}], groups=[[NS(kind='text', value='Документы в архиве ГОСТ API-123')]])
        target = NS(headers=[{'text': 'документ архива ГОСТ API-123'}, {'text': 'документ архива ГОСТ API-124'}])
        tokens = embeddings.lexical_tokens('Документы в архиве ГОСТ API-123')
        self.assertEqual(tokens, ['документ', 'архив', 'гост', 'api-123'])
        scores = embeddings.lexical_scores({'s': source}, target)
        self.assertGreater(scores[(0, 's', 0)], scores[(1, 's', 0)])
        self.assertNotIn('в', embeddings.lexical_tokens('в и для'))
        self.assertIn('не', embeddings.lexical_tokens('не'))
    def test_hybrid_uses_full_body_and_consistent_scores(self):
        from types import SimpleNamespace as NS
        source = NS(headers=[{'text': 'Общие вопросы'}, {'text': 'Другое'}], groups=[
            [NS(kind='text', value='архив резервное копирование')],
            [NS(kind='text', value='помещения расписание')]])
        template = NS(headers=[{'text': 'резервное копирование'}, {'text': 'расписание помещений'}])
        vectors = {'s': [(0, [1., 0.]), (1, [1., 0.])]}
        targets = [(0, [1., 0.]), (1, [1., 0.])]
        lexical = embeddings.lexical_scores({'s': source}, template)
        scores = embeddings.combined_scores(vectors, targets, lexical)
        self.assertGreater(scores[(0, 's', 0)], scores[(0, 's', 1)])
        self.assertEqual(embeddings.rank_sources(vectors, targets, scores=scores)[0]['target'], 0)
        self.assertEqual(embeddings.scores_for(vectors, targets, [('s', 0, 0)], scores=scores)[0]['score'], round(scores[(0, 's', 0)], 4))
    def test_empty_template_holder_is_embedded_by_name(self):
        from types import SimpleNamespace
        encoded = []
        holder = SimpleNamespace(headers=[{'text': 'Согласование документов'}], groups=[[]])
        source = {'source': [(0, [1.0, 0.0])]}
        def encode(session, tokenizer, batch):
            encoded.extend(batch)
            return [[1.0, 0.0] for _ in batch]
        with mock.patch('docflow.embeddings.model', return_value=(FakeTokenizer(), object())), mock.patch('docflow.embeddings.encode_onnx', side_effect=encode):
            target = embeddings.embed_document(holder)
        self.assertEqual(encoded, ['Согласование документов'])
        target = [(-i - 1, vector) for i, vector in target]
        self.assertEqual(embeddings.rank_sources(source, target), [
            {'source': 'source', 'head': 0, 'target': 0, 'score': 1.0}
        ])

    def test_onnx_pooling_ignores_padding_and_normalizes(self):
        from docflow.embeddings import encode_onnx
        class Tokenizer:
            def encode_batch(self, chunks):
                from types import SimpleNamespace
                return [SimpleNamespace(ids=[0, 1, 1], attention_mask=[1, 1, 0], type_ids=[0, 0, 0])]
        class Session:
            def get_inputs(self):
                from types import SimpleNamespace
                return [SimpleNamespace(name=n) for n in ('input_ids', 'attention_mask', 'token_type_ids')]
            def run(self, outputs, feeds):
                import numpy as np
                return [np.array([[[3., 0.], [0., 4.], [100., 100.]]])]
        vector = encode_onnx(Session(), Tokenizer(), ['x'])[0]
        self.assertAlmostEqual(float(vector[0]), 0.6)
        self.assertAlmostEqual(float(vector[1]), 0.8)

    def test_section_preview_is_bounded_and_private(self):
        with TemporaryDirectory() as tmp, mock.patch('docflow.embeddings.embed_document', return_value=[]), TestClient(app_factory(tmp)) as c:
            d = c.post('/api/demo').json()
            ident = d['sources'][0]['id']
            url = '/api/docs/' + ident + '/sections/0'
            response = c.get(url)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json()['heading'], d['sources'][0]['headers'][0]['text'])
            self.assertTrue(response.json()['text'])
            self.assertLessEqual(len(response.json()['text']), 2500)
            self.assertEqual(c.get('/api/docs/' + ident + '/sections/999').status_code, 404)
            c.cookies.clear()
            self.assertEqual(c.get(url).status_code, 404)

    def test_api_exposes_live_progress_and_clears_eta_when_done(self):
        entered, release = threading.Event(), threading.Event()
        def fake(doc, progress):
            progress(dict(phase='encoding', done=2, total=8, eta_seconds=30))
            entered.set()
            release.wait(5)
            return [(section, [1.0, 0.0]) for i in range(len(doc.headers)) for section in (i, -i-1)]
        with TemporaryDirectory() as tmp, mock.patch('docflow.embeddings.embed_document', side_effect=fake), TestClient(app_factory(tmp)) as c:
            try:
                d = c.post('/api/demo').json()
                self.assertTrue(entered.wait(2))
                payload = {'sources': [d['sources'][0]['id']], 'template': d['target']['id']}
                result = c.post('/api/matches', json=payload).json()
                state = result['statuses'][payload['sources'][0]]
                self.assertEqual((state['phase'], state['done'], state['total'], state['eta_seconds']), ('encoding', 2, 8, 30))
                self.assertEqual(result['suggestions'], [])
            finally:
                release.set()
            for _ in range(200):
                result = c.post('/api/matches', json=payload).json()
                if all(s['status'] == 'done' for s in result['statuses'].values()): break
                time.sleep(.01)
            self.assertTrue(all(s['phase'] == 'done' and s['eta_seconds'] == 0 for s in result['statuses'].values()))

    @skipUnless(os.environ.get('DOCFLOW_TEST_LOCAL_MODEL') == '1', 'Requires the locally installed model')
    def test_local_model_end_to_end(self):
        with TemporaryDirectory() as tmp, TestClient(app_factory(tmp)) as c:
            d = c.post('/api/demo').json()
            payload = {'sources': [s['id'] for s in d['sources']], 'template': d['target']['id']}
            for _ in range(600):
                response = c.post('/api/matches', json=payload)
                self.assertEqual(response.status_code, 200)
                result = response.json()
                if all(s['status'] in ('done', 'error') for s in result['statuses'].values()): break
                time.sleep(.1)
            self.assertTrue(all(s['status'] == 'done' for s in result['statuses'].values()), result)
            self.assertTrue(result['suggestions'])

    def test_source_body_is_split_and_template_heading_is_separate(self):
        from types import SimpleNamespace
        chunks = []
        doc = SimpleNamespace(headers=[{'text': 'Заголовок'}], groups=[[SimpleNamespace(kind='text', value=' '.join(['слово'] * 18))]])
        def encode(session, tokenizer, batch):
            chunks.extend(batch)
            return [[1.0, 0.0] for _ in batch]
        with mock.patch('docflow.embeddings.model', return_value=(FakeTokenizer(), object())), mock.patch('docflow.embeddings.encode_onnx', side_effect=encode):
            result = embeddings.embed_document(doc)
        self.assertGreater(len(result), 1)
        self.assertEqual(chunks[0], 'Заголовок')
        self.assertTrue(all(section == 0 for section, _ in result[1:]))
        self.assertEqual(result[0][0], -1)

    def test_embed_document_separates_header_and_body(self):
        from types import SimpleNamespace
        chunks = []
        doc = SimpleNamespace(headers=[{'text': 'Нужный заголовок'}], groups=[[SimpleNamespace(kind='text', value='Тело раздела не должно попасть в эмбеддинг')]])
        with mock.patch('docflow.embeddings.model', return_value=(FakeTokenizer(), object())), mock.patch('docflow.embeddings.encode_onnx', side_effect=lambda session, tokenizer, batch: chunks.extend(batch) or [[1.0, 0.0] for _ in batch]):
            embeddings.embed_document(doc)
        self.assertEqual(chunks[0], doc.headers[0]['text'])
        self.assertEqual(len(chunks), 2)

    def test_embed_document_accepts_cached_sentence_transformer(self):
        from types import SimpleNamespace
        class Encoder:
            def __init__(self): self.chunks = []; self.tokenizer = FakeTokenizer()
            def encode(self, chunks, **kwargs):
                self.chunks.extend(chunks)
                return [[1.0, 0.0] for _ in chunks]
        encoder = Encoder()
        doc = SimpleNamespace(headers=[{'text': 'Локальный заголовок'}], groups=[[]])
        with mock.patch('docflow.embeddings.model', return_value=('sentence-transformers', encoder)):
            result = embeddings.embed_document(doc)
        self.assertEqual(encoder.chunks, ['Локальный заголовок'])
        self.assertEqual(result, [(-1, [1.0, 0.0])])

    def test_rank_deduplicates_chunks_and_uses_best_similarity(self):
        suggestions = embeddings.rank({'source': [(0, [1, 0]), (0, [0, 1]), (1, [0, 1])]}, [(0, [1, 0])])
        self.assertEqual([(s['head'], s['score']) for s in suggestions], [(0, 1), (1, 0)])

    def test_scores_for_returns_requested_links_only(self):
        scores = embeddings.scores_for({'source': [(0, [1, 0]), (0, [0, 1]), (1, [0, 1])]}, [(0, [1, 0])], [('source', 0, 0), ('source', 1, 0), ('missing', 0, 0)])
        self.assertEqual(scores, [
            {'source': 'source', 'head': 0, 'target': 0, 'score': 1},
            {'source': 'source', 'head': 1, 'target': 0, 'score': 0},
        ])

    def test_rank_sources_returns_top_targets_per_source_section(self):
        suggestions = embeddings.rank_sources({'source': [(0, [1, 0]), (1, [0, 1])]}, [(0, [1, 0]), (1, [0, 1])])
        self.assertEqual([(s['head'], s['target'], s['score']) for s in suggestions], [(0, 0, 1), (0, 1, 0), (1, 1, 1), (1, 0, 0)])

    def test_progress_reports_batches_and_measured_eta(self):
        from types import SimpleNamespace
        doc = SimpleNamespace(headers=[{'text': 'Тема'}], groups=[[SimpleNamespace(kind='text', value=' '.join(['слово'] * 350))]])
        updates = []
        with mock.patch('docflow.embeddings.MAX_LENGTH', 8), mock.patch('docflow.embeddings.model', return_value=(FakeTokenizer(), object())), mock.patch('docflow.embeddings.encode_onnx', side_effect=lambda session, tokenizer, batch: [[1.0, 0.0] for _ in batch]), mock.patch('docflow.embeddings.time.monotonic', side_effect=[10, 12, 14, 16]):
            result = embeddings.embed_document(doc, progress=updates.append)
        self.assertEqual(len(result), 60)
        self.assertEqual([p['phase'] for p in updates[:2]], ['loading', 'preparing'])
        self.assertEqual([p['done'] for p in updates[2:]], [0, 32, 60])
        self.assertEqual(updates[2]['eta_seconds'], None)
        self.assertEqual(updates[3]['eta_seconds'], 2)
        self.assertEqual(updates[-1]['eta_seconds'], 0)

    def test_index_suggest_retry_isolation_and_cleanup(self):
        calls = []
        def fake(doc, progress=None):
            calls.append(1)
            if len(calls) == 1:
                raise RuntimeError('Тестовая ошибка')
            return [(section, [1.0, 0.0]) for i in range(len(doc.headers)) for section in (i, -i-1)]
        def request(c, source, target, retry=False):
            return c.post('/api/matches', json={'sources': [source], 'template': target, 'retry': retry})
        with TemporaryDirectory() as tmp, mock.patch('docflow.embeddings.embed_document', side_effect=fake), TestClient(app_factory(tmp)) as c:
            d = c.post('/api/demo').json()
            source, target = d['sources'][0]['id'], d['target']['id']
            for _ in range(200):
                r = request(c, source, target).json()
                if all(s['status'] in ('done', 'error') for s in r['statuses'].values()): break
                time.sleep(.01)
            self.assertEqual(r['statuses'][source]['status'], 'error')
            self.assertEqual(r['statuses'][source]['error'], 'Тестовая ошибка')
            request(c, source, target, True)
            for _ in range(200):
                r = request(c, source, target).json()
                if all(s['status'] == 'done' for s in r['statuses'].values()): break
                time.sleep(.01)
            self.assertTrue(r['suggestions'])
            self.assertEqual(r['suggestions'][0]['source'], source)
            cookie = c.cookies.get('docflow_session')
            c.cookies.clear()
            self.assertEqual(request(c, source, target).status_code, 404)
            c.cookies.set('docflow_session', cookie)
            st = c.app.state.store
            with st.db() as db:
                db.execute('UPDATE docs SET created=0 WHERE id=?', (source,))
            st.clean()
            with st.db() as db:
                self.assertEqual(db.execute('SELECT COUNT(*) FROM vectors WHERE doc_id=?', (source,)).fetchone()[0], 0)
                self.assertIsNone(db.execute('SELECT * FROM document_index WHERE doc_id=?', (source,)).fetchone())
