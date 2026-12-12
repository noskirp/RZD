import tempfile
import json
import time
from unittest import TestCase, mock

from docflow import retrieval, embeddings
from docflow.server import Storage
from docflow.word import paragraph
from test_pipeline import remake, heading, SRC
from docflow.orchestration_runs import choose_documents
from docflow.orchestration_runs import QUERY_REQUEST, OUTLINE_REQUEST
from docflow.ai import Service
from docflow.server import app_factory
from fastapi.testclient import TestClient


class ParentRetrieval(TestCase):
    def test_api_query_to_parent_documents_to_generation_context(self):
        calls = []
        def chat(svc, system, raw):
            data = json.loads(raw)
            calls.append((system,data))
            if system == QUERY_REQUEST:
                return json.dumps(dict(queries=['diagnostic E17'],keywords=['E17'],source_ids=list(data['documents']),whole_documents=False))
            if system == OUTLINE_REQUEST:
                self.assertEqual(list(data['documents']),[ids[0]])
                return json.dumps(dict(title='Answer',sections=[dict(title='Diagnosis')]))
            if 'context' in data:
                self.assertEqual(list(data['context']),[ids[0]])
                texts = ' '.join(s['text'] for s in data['context'][ids[0]]['sections'])
                self.assertIn('EXTRA PARENT SECTION',texts)
                self.assertNotIn('UNRELATED SECOND',texts)
                return json.dumps(dict(routes=[dict(source=ids[0],head=0,rule='custom',instruction='Explain E17')]))
            self.assertIn('E17 means memory issue',data['source'])
            self.assertNotIn('UNRELATED SECOND',raw)
            return 'E17 means memory issue'
        def wait(client,path,states):
            deadline=time.monotonic()+10
            while time.monotonic()<deadline:
                value=client.get(path).json()
                if value['status'] in states:return value
                time.sleep(.02)
            self.fail('Orchestration timed out')
        with tempfile.TemporaryDirectory() as folder, mock.patch('docflow.server.Storage.queue_index'), mock.patch('docflow.retrieval.ready',return_value=True), mock.patch.object(Service,'chat',chat), TestClient(app_factory(folder)) as client:
            ids=[]
            for name,doc in [('first.docx',remake(SRC,[heading('Diagnostic'),paragraph('E17 means memory issue'),heading('More'),paragraph('EXTRA PARENT SECTION')])),('second.docx',remake(SRC,[heading('Noise'),paragraph('UNRELATED SECOND')]))]:
                ids.append(client.post('/api/docs',files={'file':(name,doc.bytes())}).json()['id'])
            with mock.patch('docflow.retrieval.search_vectors',return_value=[dict(doc_id=ids[0],head=0,score=.9)]):
                cfg=dict(base='http://localhost/v1',model='mock')
                response=client.post('/api/orchestrations',json=dict(sources=ids,request='Explain E17',service=cfg))
                path='/api/orchestrations/'+response.json()['id']
                ready=wait(client,path,('ready','error'))
                self.assertEqual(ready['status'],'ready',ready)
                self.assertEqual(ready['plan']['source_ids'],[ids[0]])
                self.assertEqual(ready['plan']['context'][0]['heads'],[-1,0,1])
                run=client.post(path+'/run',json=dict(service=cfg))
                self.assertEqual(run.status_code,202,run.text)
                self.assertEqual(wait(client,path,('done','error'))['status'],'done')
        self.assertEqual(calls[0][0],QUERY_REQUEST)
        self.assertEqual(calls[1][0],OUTLINE_REQUEST)

    def test_rewrite_ranks_child_vectors_then_selects_whole_parents(self):
        refs = [dict(id='a',name='first.docx',revision='ra'),dict(id='b',name='second.docx',revision='rb'),dict(id='c',name='third.docx',revision='rc')]
        docs = {r['id']: remake(SRC,[heading(r['id']),paragraph('content '+r['id'])]) for r in refs}
        calls = []
        class Fake:
            authorize = None
            def chat(self, system, content):
                calls.append(json.loads(content))
                return json.dumps(dict(queries=['overheating diagnosis'],keywords=['E17'],source_ids=['a','b','c'],whole_documents=False))
        store = mock.Mock()
        hits = [dict(doc_id='b',head=0,quote='hot',score=.9),dict(doc_id='b',head=0,quote='temp',score=.8),dict(doc_id='a',head=0,quote='issue',score=.7)]
        with mock.patch('docflow.retrieval.ready',return_value=True), mock.patch('docflow.retrieval.search_vectors',return_value=hits) as search:
            selected = choose_documents(store,'alice',docs,refs,'why E17?',Fake())
        self.assertEqual([r['id'] for r in selected],['b','a'])
        self.assertEqual([r['position'] for r in selected],[2,1])
        self.assertIn('overheating diagnosis',search.call_args.args[3])
        self.assertIn('E17',' '.join(search.call_args.args[3]))
        self.assertEqual(search.call_args.args[4],{'a':'ra','b':'rb','c':'rc'})

    def test_explicit_full_document_not_lost_to_vector_ranking(self):
        refs = [dict(id='a',name='first.docx',revision='ra'),dict(id='b',name='second.docx',revision='rb')]
        docs = {r['id']: remake(SRC,[paragraph('content')]) for r in refs}
        class Fake:
            authorize = None
            def chat(self, system, content):
                return json.dumps(dict(queries=['expand'],keywords=[],source_ids=['a'],whole_documents=True))
        with mock.patch('docflow.retrieval.search_vectors',side_effect=AssertionError('Complete document must not be ranked out')):
            self.assertEqual([r['id'] for r in choose_documents(mock.Mock(),'alice',docs,refs,'first document in full',Fake())],['a'])

    def test_excluded_documents_never_enter_vector_search(self):
        refs = [dict(id='a',name='first.docx',revision='ra'),dict(id='b',name='second.docx',revision='rb')]
        docs = {r['id']: remake(SRC,[paragraph('content')]) for r in refs}
        class Fake:
            authorize = None
            def chat(self, system, content):
                return json.dumps(dict(queries=['temperature'],keywords=['температура'],source_ids=['a'],whole_documents=False))
        with mock.patch('docflow.retrieval.ready',return_value=True), mock.patch('docflow.retrieval.search_vectors',return_value=[dict(doc_id='a')]) as search:
            choose_documents(mock.Mock(),'alice',docs,refs,'temperature only in first',Fake())
        self.assertEqual(search.call_args.args[2],['a'])

    def test_vector_matches_map_to_current_document_and_section(self):
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(Storage, 'queue_index'):
            store = Storage(folder, 1, 30)
            try:
                docs = [remake(SRC, [heading('А'), paragraph('RED')]),
                        remake(SRC, [heading('Б'), paragraph('BLUE')])]
                entries = [store.add('alice', str(i)+'.docx', doc.bytes()) for i, doc in enumerate(docs)]
                def vectors(values, query=False):
                    return [[1., 0.] if ('RED' in value or 'query red' in value) else [0., 1.] for value in values]
                with mock.patch('docflow.retrieval.vectors', side_effect=vectors), mock.patch('docflow.embeddings.token_offsets', side_effect=lambda s: [(i,i+1) for i in range(len(s))]):
                    for entry, doc in zip(entries, docs):
                        retrieval.index(store, entry['id'], doc)
                    revisions = {entry['id']: retrieval.document_revision(doc) for entry, doc in zip(entries,docs)}
                    hits = retrieval.search_vectors(store, 'alice', [e['id'] for e in entries], ['query red'], revisions, limit=1)
                    self.assertEqual(len(hits),1)
                    self.assertEqual(hits[0]['doc_id'],entries[0]['id'])
                    self.assertEqual(hits[0]['head'],0)
                    self.assertIn('RED',hits[0]['quote'])
                    restricted = retrieval.search_vectors(store, 'alice', [entries[1]['id']], ['query red'], revisions, limit=10)
                    self.assertTrue(all(hit['doc_id'] == entries[1]['id'] for hit in restricted))
                    with self.assertRaises(Exception):
                        retrieval.search_vectors(store, 'bob', [entries[0]['id']], ['query red'], revisions)
            finally:
                store.close()

    def test_absent_vectors_are_reported(self):
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(Storage, 'queue_index'):
            store = Storage(folder, 1, 30)
            try:
                doc = remake(SRC, [paragraph('TEXT')])
                entry = store.add('alice', 'source.docx', doc.bytes())
                with self.assertRaisesRegex(ValueError, 'индекс'):
                    retrieval.search_vectors(store, 'alice', [entry['id']], ['TEXT'], {entry['id']:retrieval.document_revision(doc)})
            finally:
                store.close()
