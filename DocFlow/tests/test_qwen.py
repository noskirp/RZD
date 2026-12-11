"""Contracts for the local encoder and the evidence index migration."""
import json
import re
import tempfile
import os
from unittest import TestCase, mock, skipUnless
from types import SimpleNamespace

from docflow import embeddings, retrieval
from docflow.server import Storage
from docflow.word import paragraph, text
from test_pipeline import SRC, remake, heading


def offsets(value):
    return [m.span() for m in re.finditer(r'\S+', value)]


class QwenTests(TestCase):
    def test_missing_qwen_never_loads_a_different_model(self):
        with mock.patch.object(embeddings, '_model', None), mock.patch('sentence_transformers.SentenceTransformer', side_effect=OSError('missing')) as load:
            with self.assertRaisesRegex(RuntimeError,'Qwen3'):
                embeddings.model()
        self.assertEqual(load.call_count,1)
        self.assertEqual(load.call_args.args[0],'Qwen/Qwen3-Embedding-0.6B')

    def test_only_qwen_loader_is_offline_and_pinned(self):
        import torch
        fake = SimpleNamespace(max_seq_length=0,get_sentence_embedding_dimension=lambda:1024)
        with mock.patch.object(embeddings, '_model', None), mock.patch('torch.cuda.is_available', return_value=False), mock.patch('sentence_transformers.SentenceTransformer', return_value=fake) as load:
            backend = embeddings.model()
        self.assertEqual(backend[0], 'sentence-transformers')
        self.assertEqual(load.call_args.args[0], 'Qwen/Qwen3-Embedding-0.6B')
        self.assertEqual(len(load.call_args.kwargs['revision']), 40)
        self.assertTrue(load.call_args.kwargs['local_files_only'])
        self.assertFalse(load.call_args.kwargs['trust_remote_code'])
        self.assertEqual(fake.max_seq_length, 2048)

    def test_query_instruction_and_oversized_suffix_are_encoded(self):
        import numpy as np
        calls = []
        class Encoder:
            prompts = {'query': 'Search: '}
            def encode(self, texts, **kwargs):
                calls.append((texts, kwargs))
                return np.array([[1., float('TAILFACT' in t)] for t in texts])
        with mock.patch.object(embeddings, 'model', return_value=('sentence-transformers', Encoder())), mock.patch.object(embeddings, 'token_offsets', side_effect=offsets):
            result = embeddings.encode(['word '*2300+'TAILFACT'], query=True)
        self.assertGreater(sum(len(texts) for texts, _ in calls), 1)
        self.assertTrue(any('TAILFACT' in t for texts, _ in calls for t in texts))
        self.assertTrue(all(kw.get('prompt_name') == 'query' for _, kw in calls))
        self.assertEqual(len(result), 1)
        self.assertGreater(result[0][1], 0)
        self.assertAlmostEqual(sum(v*v for v in result[0]), 1.)

    def test_large_quotes_keep_all_original_addresses(self):
        source = remake(SRC, [heading('Оборудование'), paragraph('Начало. '*80), paragraph('Давление 10 МПа. '*80)])
        with mock.patch.object(embeddings, 'token_offsets', side_effect=offsets):
            chunks = list(retrieval.windows(source, 'Паспорт.docx'))
        self.assertTrue(any(len(c['quote']) > 400 for c in chunks))
        self.assertTrue(any(len(c['addresses']) > 1 for c in chunks))
        for chunk in chunks:
            self.assertLessEqual(len(offsets(chunk['quote'])), 512)
            for address in chunk['addresses']:
                original = text(source.body[address['item']])
                self.assertEqual(original[address['start']:address['end']], address['quote'])
        from docflow.orchestration_runs import select_evidence
        hits = [dict(c, id=str(i), doc_id='s', revision='rev') for i,c in enumerate(chunks)]
        resolved = select_evidence({'s':source}, hits)
        self.assertTrue(any('10 МПа' in e['quote'] for e in resolved))

    def test_new_index_keeps_historical_evidence_but_never_searches_it(self):
        with tempfile.TemporaryDirectory() as path, mock.patch.object(Storage, 'queue_index'), mock.patch.object(embeddings, 'token_offsets', side_effect=offsets), mock.patch('docflow.retrieval.vectors', return_value=[[1.,0.]]):
            store = Storage(path,1,30)
            try:
                source = remake(SRC, [paragraph('Давление 10 МПа.')])
                entry = store.add('owner','passport.docx',source.bytes())
                retrieval.index(store,entry['id'],source)
                with store.db() as db:
                    db.execute("INSERT INTO evidence VALUES('legacy',?,?,0,0,0,6,'OLDSECRET','',?,?)", (entry['id'],retrieval.document_revision(source),json.dumps([1.,0.]),'retired-model'))
                result = retrieval.search(store,'owner',[entry['id']],'Давление')
                self.assertFalse(any(r['id']=='legacy' for r in result['results']))
                self.assertTrue(retrieval.ready(store,entry['id']))
                with store.db() as db:
                    self.assertIsNotNone(db.execute("SELECT 1 FROM evidence WHERE id='legacy'").fetchone())
                    db.execute("UPDATE evidence_versions SET model='retired-model'")
                self.assertFalse(retrieval.ready(store,entry['id']))
            finally:
                store.close()

    def test_missing_assets_recover_without_overwriting_or_searching_old_windows(self):
        with tempfile.TemporaryDirectory() as path, mock.patch.object(Storage,'queue_index'):
            store=Storage(path,1,30)
            try:
                document=remake(SRC,[paragraph('Контроль оборудования. '*200+'Давление 10 МПа.')])
                entry=store.add('owner','passport.docx',document.bytes())
                with mock.patch.object(embeddings,'token_offsets',side_effect=lambda value:[(i,i+1) for i in range(len(value))]), mock.patch.object(retrieval,'vectors',side_effect=RuntimeError('temporarily offline')):
                    retrieval.index(store,entry['id'],document)
                    self.assertFalse(retrieval.ready(store,entry['id']))
                with store.db() as db:
                    historical={r['id']:r['quote'] for r in db.execute('SELECT * FROM evidence')}
                with mock.patch.object(embeddings,'token_offsets',side_effect=offsets), mock.patch.object(retrieval,'vectors',side_effect=lambda texts,**kw:[[1.,0.] for _ in texts]):
                    retrieval.index(store,entry['id'],document)
                    self.assertTrue(retrieval.ready(store,entry['id']))
                    result=retrieval.search(store,'owner',[entry['id']],'Давление',limit=30)
                self.assertEqual(result['mode'],'hybrid')
                self.assertTrue(result['results'])
                self.assertFalse(set(historical)&{r['id'] for r in result['results']})
                with store.db() as db:
                    for ident,quote in historical.items():
                        self.assertEqual(db.execute('SELECT quote FROM evidence WHERE id=?',(ident,)).fetchone()['quote'],quote)
            finally:
                store.close()

    @skipUnless(os.environ.get('DOCFLOW_TEST_LOCAL_MODEL')=='1','Requires the locally installed Qwen')
    def test_real_qwen_preserves_long_suffix_and_searches_private_quotes(self):
        import numpy as np
        from fastapi.testclient import TestClient
        from docflow.server import app_factory
        prefix='Технические требования к эксплуатации оборудования. '*40
        vectors=np.asarray(embeddings.encode([prefix+'Давление 5 МПа.',prefix+'Давление 10 МПа.']))
        self.assertEqual(vectors.shape,(2,1024))
        self.assertGreater(float(np.max(np.abs(vectors[0]-vectors[1]))),1e-5)
        self.assertTrue(np.allclose(np.linalg.norm(vectors,axis=1),1.,atol=1e-4))
        with tempfile.TemporaryDirectory() as path, mock.patch.object(Storage,'queue_index'), TestClient(app_factory(path)) as client:
            original=remake(SRC,[heading('М-120'),paragraph('Рабочее давление модели М-120 составляет 10 МПа. '+ 'Проверка оборудования. '*70)])
            entry=client.post('/api/docs',files={'file':('passport.docx',original.bytes())}).json()
            result=client.post('/api/search',json={'sources':[entry['id']],'query':'Какое рабочее давление модели М-120?','limit':5})
            self.assertEqual(result.status_code,200,result.text)
            self.assertEqual(result.json()['mode'],'hybrid')
            self.assertTrue(any('10 МПа' in hit['quote'] for hit in result.json()['results']))
            client.cookies.clear()
            self.assertEqual(client.post('/api/search',json={'sources':[entry['id']],'query':'Давление'}).status_code,404)
