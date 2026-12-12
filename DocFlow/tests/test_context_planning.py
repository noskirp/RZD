import json
from unittest import TestCase
from docflow.orchestration_runs import plan_contexts, QUERY_REQUEST, OUTLINE_REQUEST
from docflow.word import paragraph
from test_pipeline import remake, heading, SRC
import time
from unittest import mock
import tempfile
from pathlib import Path
from fastapi.testclient import TestClient
from docflow.ai import Service
from docflow.server import app_factory
from docflow.word import Word, text
from docflow.word import w
from lxml import etree as E


class TwoLevelPlanning(TestCase):
    def test_missing_table_selection_is_requested_again(self):
        table=E.Element(w('tbl'))
        E.SubElement(E.SubElement(table,w('tr')),w('tc')).append(paragraph('TABLE'))
        doc=remake(SRC,[heading('Section'),table])
        calls=[]
        class Fake:
            authorize=None
            def chat(self,system,raw):
                data=json.loads(raw);calls.append(data)
                if system==OUTLINE_REQUEST:
                    return json.dumps({'title':'Output','sections':[{'title':'Section'}]})
                route={'source':'a','head':0,'rule':'direct'}
                if 'correction' in data:route['tables']=[1]
                return json.dumps({'routes':[route]})
        result=plan_contexts({'a':doc},[dict(id='a',name='a.docx',revision='r')],'copy',Fake(),whole_documents=True)
        self.assertEqual(len(calls),3)
        self.assertEqual(result['sections'][0]['context'][0]['tables'],[1])

    def test_three_actual_passports_keep_selected_tables_in_corresponding_output_sections(self):
        sent=[]
        def chat(svc, system, raw):
            data=json.loads(raw)
            if system==QUERY_REQUEST:
                return json.dumps({'source_ids':list(data['documents']),'queries':[],'keywords':[],'whole_documents':True})
            if system==OUTLINE_REQUEST:
                return json.dumps({'title':'Output','sections':[{'title':'OUT '+str(i)} for i in range(3)]})
            if 'context' in data:
                target=int(data['section']['title'].split()[-1])
                routes=[]
                for position,(ident,document) in enumerate(data['context'].items()):
                    for section in document['sections']:
                        routes.append(dict(source=ident,head=section['head'],rule='custom',instruction='Rewrite using context',group=0,
                            tables=[t['item'] for t in section['tables']] if position==target else []))
                return json.dumps(dict(routes=routes))
            sent.append(data)
            return data['source']
        folder=Path(__file__).resolve().parents[1]/'eval'/'datasets'/'three_doc_qa'/'inputs'
        files=sorted(folder.glob('*.docx'))
        self.assertEqual(len(files),3)
        with tempfile.TemporaryDirectory() as temp, mock.patch('docflow.server.Storage.queue_index'), mock.patch.object(Service,'chat',chat), TestClient(app_factory(temp)) as c:
            ids=[c.post('/api/docs',files={'file':(f.name,f.read_bytes())}).json()['id'] for f in files]
            cfg={'base':'http://localhost/v1','model':'mock'}
            response=c.post('/api/orchestrations',json={'sources':ids,'request':'Rewrite all three with context','service':cfg})
            path='/api/orchestrations/'+response.json()['id']
            ready=self.wait(c,path,('ready','error'))
            self.assertEqual(ready['status'],'ready',ready)
            run=c.post(path+'/run',json={'service':cfg})
            done=self.wait(c,path,('done','error'))
            self.assertEqual(done['status'],'done',done)
            result=Word(c.get('/api/jobs/'+run.json()['id']+'/file').content)
            self.assertEqual(len(result.body.findall(w('tbl'))),3)
            audit=c.get('/api/jobs/'+run.json()['id']+'/audit').json()['fragments']
            tables=[entry for entry in audit if entry.get('kind')=='table']
            self.assertEqual(len(tables),3)
            for entry in tables:
                target=int(entry['target_heading'].split()[-1])
                self.assertEqual({e['source_id'] for e in entry['evidence']},{ids[target]})
            self.assertTrue(sent)
            for call in sent:
                self.assertEqual({e['source_id'] for e in call['reference_context']},set(ids))

    def test_supporting_document_provides_context_without_inserting_its_table(self):
        sent = []
        def table(value):
            node=E.Element(w('tbl'))
            E.SubElement(E.SubElement(node,w('tr')),w('tc')).append(paragraph(value))
            return node
        def chat(svc, system, raw):
            data=json.loads(raw)
            if system==QUERY_REQUEST:
                return json.dumps({'source_ids':list(data['documents']),'queries':['both'],'keywords':[],'whole_documents':True})
            if system==OUTLINE_REQUEST:
                return json.dumps({'title':'Output','sections':[{'title':'A'}]})
            if 'context' in data:
                routes=[]
                for ident,document in data['context'].items():
                    source_section=next(s for s in document['sections'] if s['head']==0)
                    self.assertEqual(len(source_section['tables']),1)
                    chosen=[source_section['tables'][0]['item']] if document['name']=='a.docx' else []
                    routes.append(dict(source=ident,head=0,rule='custom',instruction='Use both sources',group=0,tables=chosen))
                return json.dumps(dict(routes=routes))
            sent.append(data)
            return data['source']
        with tempfile.TemporaryDirectory() as folder, mock.patch('docflow.server.Storage.queue_index'), mock.patch.object(Service,'chat',chat), TestClient(app_factory(folder)) as c:
            first=remake(SRC,[heading('A'),paragraph('A text'),table('A table')])
            second=remake(SRC,[heading('B'),paragraph('B supporting text'),table('B table')])
            ids=[c.post('/api/docs',files={'file':(name,doc.bytes())}).json()['id'] for name,doc in [('a.docx',first),('b.docx',second)]]
            cfg={'base':'http://localhost/v1','model':'mock'}
            response=c.post('/api/orchestrations',json={'sources':ids,'request':'Prepare A using B as context','service':cfg})
            path='/api/orchestrations/'+response.json()['id']
            ready=self.wait(c,path,('ready','error'))
            self.assertEqual(ready['status'],'ready',ready)
            run=c.post(path+'/run',json={'service':cfg})
            done=self.wait(c,path,('done','error'))
            self.assertEqual(done['status'],'done',done)
            output=Word(c.get('/api/jobs/'+run.json()['id']+'/file').content)
            tables=output.body.findall(w('tbl'))
            self.assertEqual(len(tables),1)
            self.assertIn('A table',text(tables[0]))
            self.assertTrue(any('B supporting text' in json.dumps(call,ensure_ascii=False) for call in sent))

    def test_rewritten_text_keeps_table_position_and_cross_document_context(self):
        sent = []
        table = E.Element(w('tbl'))
        E.SubElement(E.SubElement(table, w('tr')), w('tc')).append(paragraph('TABLE VALUE'))
        def chat(svc, system, raw):
            data = json.loads(raw)
            if system == QUERY_REQUEST:
                return json.dumps({'source_ids':list(data['documents']),'queries':['both'],'keywords':[],'whole_documents':True})
            if system == OUTLINE_REQUEST:
                return json.dumps({'title':'Output','sections':[{'title':'Combined'}]})
            if 'context' in data:
                return json.dumps({'routes':[{'source':i,'head':0,'rule':'custom','instruction':'Rewrite','group':0,
                    'tables':[table['item'] for section in data['context'][i]['sections'] if section['head']==0 for table in section['tables']]} for i in data['context']]})
            sent.append(data)
            return data['source']
        with tempfile.TemporaryDirectory() as folder, mock.patch('docflow.server.Storage.queue_index'), mock.patch.object(Service,'chat',chat), TestClient(app_factory(folder)) as c:
            first = remake(SRC, [heading('A'), paragraph('BEFORE TABLE'), table, paragraph('AFTER TABLE')])
            second = remake(SRC, [heading('B'), paragraph('OTHER DOCUMENT')])
            ids=[c.post('/api/docs',files={'file':(name,doc.bytes())}).json()['id'] for name,doc in [('a.docx',first),('b.docx',second)]]
            cfg={'base':'http://localhost/v1','model':'mock'}
            response=c.post('/api/orchestrations',json={'sources':ids,'request':'rewrite using both documents','service':cfg})
            path='/api/orchestrations/'+response.json()['id']
            self.assertEqual(self.wait(c,path,('ready','error'))['status'],'ready')
            run=c.post(path+'/run',json={'service':cfg})
            self.assertEqual(run.status_code,202,run.text)
            done=self.wait(c,path,('done','error'))
            self.assertEqual(done['status'],'done',done)
            output=Word(c.get('/api/jobs/'+run.json()['id']+'/file').content)
            self.assertEqual(len(output.body.findall(w('tbl'))),1)
            nodes=list(output.body)
            table_pos=next(i for i,node in enumerate(nodes) if node.tag==w('tbl'))
            self.assertTrue(any('BEFORE TABLE' in text(node) for node in nodes[:table_pos]))
            self.assertTrue(any('AFTER TABLE' in text(node) for node in nodes[table_pos+1:]))
            self.assertGreaterEqual(len(sent),2)
            for payload in sent:
                context=json.dumps(payload['reference_context'])
                self.assertIn('OTHER DOCUMENT',context)
                self.assertIn('BEFORE TABLE',context)
                self.assertIn('AFTER TABLE',context)
            audit=c.get('/api/jobs/'+run.json()['id']+'/audit').json()['fragments']
            generated=[record for record in audit if record['rule']=='custom']
            self.assertTrue(generated)
            for record in generated:
                self.assertEqual({e['source_id'] for e in record['evidence']},set(ids))

    def test_direct_transfer_preserves_text_table_text_order(self):
        table = E.Element(w('tbl'))
        E.SubElement(E.SubElement(table, w('tr')), w('tc')).append(paragraph('TABLE VALUE'))
        source = remake(SRC, [heading('Source'), paragraph('BEFORE TABLE'), table, paragraph('AFTER TABLE')])
        def chat(svc, system, raw):
            data = json.loads(raw)
            if system == QUERY_REQUEST:
                return json.dumps({'source_ids':list(data['documents']),'queries':['copy'],'keywords':[],'whole_documents':True})
            if system == OUTLINE_REQUEST:
                return json.dumps({'title':'Result','sections':[{'title':'Output'}]})
            ident = next(iter(data['context']))
            selected=next(s for s in data['context'][ident]['sections'] if s['head']==0)
            return json.dumps({'routes':[{'source':ident,'head':0,'rule':'direct','tables':[t['item'] for t in selected['tables']]}]})
        with tempfile.TemporaryDirectory() as folder, mock.patch('docflow.server.Storage.queue_index'), mock.patch.object(Service,'chat',chat), TestClient(app_factory(folder)) as c:
            ident = c.post('/api/docs',files={'file':('source.docx',source.bytes())}).json()['id']
            cfg = {'base':'http://localhost/v1','model':'mock'}
            response = c.post('/api/orchestrations',json={'sources':[ident],'request':'copy section','service':cfg})
            path = '/api/orchestrations/'+response.json()['id']
            self.assertEqual(self.wait(c,path,('ready','error'))['status'],'ready')
            run = c.post(path+'/run',json={'service':cfg})
            self.assertEqual(self.wait(c,path,('done','error'))['status'],'done')
            output = Word(c.get('/api/jobs/'+run.json()['id']+'/file').content)
            value = text(output.body)
            self.assertLess(value.index('BEFORE TABLE'),value.index('TABLE VALUE'))
            self.assertLess(value.index('TABLE VALUE'),value.index('AFTER TABLE'))

    def test_same_source_section_can_be_used_by_two_generation_instances(self):
        doc = remake(SRC, [heading('Input'), paragraph('SOURCE')])
        class Fake:
            authorize = None
            def chat(self, system, raw):
                value = json.loads(raw)
                if 'documents' in value:
                    return json.dumps({'title':'Result','context':[{'source':'a','heads':[0]}], 'sections':[{'title':'Output'}]})
                return json.dumps({'routes':[{'source':'a','head':0,'rule':'custom','instruction':'Explain','group':0},
                                              {'source':'a','head':0,'rule':'custom','instruction':'Summarize','group':1}]})
        result = plan_contexts({'a':doc},[dict(id='a',name='a.docx',revision='r')],'explain and summarize',Fake())
        self.assertEqual({e['group'] for e in result['sections'][0]['evidence']}, {0, 1})

    def test_two_sources_contribute_to_one_generation_in_target_section(self):
        sent = []
        def chat(svc, system, raw):
            data = json.loads(raw)
            if system == QUERY_REQUEST:
                return json.dumps({'source_ids':list(data['documents']),'queries':['both'],'keywords':[],'whole_documents':True})
            if system == OUTLINE_REQUEST:
                ids = list(data['documents'])
                return json.dumps({'title':'Output','sections':[{'title':'Combined'}]})
            if 'context' in data:
                return json.dumps({'routes':[{'source':i,'head':0,'rule':'custom','instruction':'Combine','group':0} for i in data['context']]})
            sent.append(data)
            return 'RESULT ' + data['source']
        with tempfile.TemporaryDirectory() as folder, mock.patch('docflow.server.Storage.queue_index'), mock.patch.object(Service,'chat',chat), TestClient(app_factory(folder)) as c:
            ids = []
            for name, value in [('first.docx','ALPHA'), ('second.docx','BETA')]:
                source = remake(SRC, [heading(name), paragraph(value)])
                ids.append(c.post('/api/docs',files={'file':(name,source.bytes())}).json()['id'])
            cfg = {'base':'http://localhost/v1','model':'mock'}
            response = c.post('/api/orchestrations',json={'sources':ids,'request':'combine both','service':cfg})
            path = '/api/orchestrations/'+response.json()['id']
            ready = self.wait(c,path,('ready','error'))
            self.assertEqual(ready['status'],'ready',ready)
            run = c.post(path+'/run',json={'service':cfg})
            self.assertEqual(run.status_code,202,run.text)
            result = self.wait(c,path,('done','error'))
            self.assertEqual(result['status'],'done',result)
            self.assertEqual(len(sent),1)
            self.assertIn('ALPHA',sent[0]['source'])
            self.assertIn('BETA',sent[0]['source'])
            output = Word(c.get('/api/jobs/'+run.json()['id']+'/file').content)
            self.assertIn('RESULT',text(output.body))
            audit = c.get('/api/jobs/'+run.json()['id']+'/audit').json()['fragments']
            self.assertEqual({e['source_id'] for r in audit for e in r['evidence']},set(ids))

    def test_multiple_sources_can_share_one_generation_context(self):
        docs = {'a': remake(SRC, [heading('A'), paragraph('Alpha')]),
                'b': remake(SRC, [heading('B'), paragraph('Beta')])}
        refs = [dict(id=i, name=i+'.docx', revision=i) for i in docs]
        class Fake:
            authorize = None
            def chat(self, system, raw):
                value = json.loads(raw)
                if 'documents' in value:
                    return json.dumps({'title':'Combined','context':[{'source':'a','heads':[0]},{'source':'b','heads':[0]}], 'sections':[{'title':'Combined'}]})
                return json.dumps({'routes':[{'source':i,'head':0,'rule':'custom','instruction':'Combine','group':0} for i in ('a','b')]})
        plan = plan_contexts(docs, refs, 'combine both', Fake())
        self.assertEqual({e['source_id'] for e in plan['sections'][0]['evidence']}, {'a','b'})
        self.assertEqual({e['group'] for e in plan['sections'][0]['evidence']}, {0})

    def test_first_document_and_every_section_go_to_second_level(self):
        first = remake(SRC, [paragraph('PREAMBLE'), heading('Part A'), paragraph('A CONTENT'), heading('Part B'), paragraph('B CONTENT')])
        other = remake(SRC, [heading('Other'), paragraph('OTHER CONTENT')])
        calls = []
        class Fake:
            authorize = None
            def chat(self, system, raw):
                value = json.loads(raw)
                calls.append(value)
                if 'documents' in value:
                    return json.dumps({'title':'Expanded','context':[{'source':'first','heads':[-1,0,1]}],
                        'sections':[{'title':'Part A'}, {'title':'Part B'}]})
                section = value['section']['title']
                return json.dumps({'routes':[{'source':'first','head':-1 if section == 'Part A' else 1,
                    'rule':'custom','instruction':'Expand twice'}]})
        refs = [{'id':'first','name':'99.docx','revision':'r1'}, {'id':'second','name':'01.docx','revision':'r2'}]
        result = plan_contexts({'first':first,'second':other},refs,'перенеси только первый документ, расширив его в 2 раза',Fake())
        self.assertEqual(result['source_ids'], ['first'])
        self.assertEqual(result['context'][0]['heads'], [-1,0,1])
        for value in calls[1:]:
            self.assertEqual(set(value['context']), {'first'})
            content = json.dumps(value,ensure_ascii=False)
            for expected in ('PREAMBLE', 'A CONTENT', 'B CONTENT'):
                self.assertIn(expected, content)
            self.assertNotIn('OTHER CONTENT', content)

    def wait(self, client, path, statuses):
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            value = client.get(path).json()
            if value['status'] in statuses:
                return value
            time.sleep(.01)
        self.fail(str(value))

    def test_api_builds_two_targets_without_access_to_excluded_sections(self):
        calls = []
        def chat(svc, system, raw):
            data = json.loads(raw)
            calls.append(data)
            if system == QUERY_REQUEST:
                return json.dumps({'source_ids':list(data['documents']),'queries':['selected'],'keywords':[],'whole_documents':True})
            if system == OUTLINE_REQUEST:
                return json.dumps({'title':'Output','sections':[{'title':'Copy'},{'title':'Rewrite'}]})
            if 'context' in data:
                ident = next(iter(data['context']))
                self.assertIn('SECRET OTHER SECTION',raw)
                return json.dumps({'routes':[{'source':ident,'head':0,'rule':'direct' if data['section']['title']=='Copy' else 'custom','instruction':'expand'}]})
            self.assertIn('source', data)
            self.assertNotIn('SECRET OTHER SECTION', raw)
            return 'Expanded ' + data['source']
        with tempfile.TemporaryDirectory() as folder, mock.patch('docflow.server.Storage.queue_index'), mock.patch('docflow.retrieval.search', side_effect=AssertionError('unexpected search')), mock.patch.object(Service,'chat',chat), TestClient(app_factory(folder)) as c:
            source = remake(SRC, [heading('Included'), paragraph('VISIBLE SOURCE'), heading('Excluded'), paragraph('SECRET OTHER SECTION')])
            ident = c.post('/api/docs',files={'file':('source.docx',source.bytes())}).json()['id']
            cfg = {'base':'http://localhost/v1','model':'mock'}
            response = c.post('/api/orchestrations',json={'sources':[ident],'request':'copy and expand selected section','service':cfg})
            self.assertEqual(response.status_code,202,response.text)
            path = '/api/orchestrations/'+response.json()['id']
            ready = self.wait(c,path,('ready','error'))
            self.assertEqual(ready['status'],'ready',ready)
            self.assertEqual(ready['plan']['context'][0]['heads'],[-1,0,1])
            self.assertEqual([s['context'][0]['rule'] for s in ready['plan']['sections']],['direct','custom'])
            run = c.post(path+'/run',json={'service':cfg})
            self.assertEqual(run.status_code,202,run.text)
            result = self.wait(c,path,('done','error'))
            self.assertEqual(result['status'],'done',result)
            document = Word(c.get('/api/jobs/'+run.json()['id']+'/file').content)
            body = text(document.body)
            self.assertEqual(body.count('VISIBLE SOURCE'),2)
            self.assertIn('Expanded VISIBLE SOURCE',body)
            self.assertNotIn('SECRET OTHER SECTION',body)
            self.assertEqual(len([v for v in calls if 'source' in v]),1)

    def test_scoped_contexts_and_independent_target_routes(self):
        first = remake(SRC, [heading('Included'), paragraph('FIRST ALLOWED'), heading('Excluded'), paragraph('FIRST EXCLUDED')])
        second = remake(SRC, [heading('Other'), paragraph('SECOND EXCLUDED')])
        calls = []
        class Service:
            authorize = None
            def chat(self, system, content):
                payload = json.loads(content)
                calls.append(payload)
                if 'documents' in payload:
                    return json.dumps({'title':'Result','context':[{'source':'a','heads':[0]}],
                        'sections':[{'title':'Copy'},{'title':'Rewrite'}]})
                self_test.assertEqual(set(payload['context']), {'a'})
                self_test.assertIn('FIRST ALLOWED', json.dumps(payload))
                self_test.assertNotIn('FIRST EXCLUDED', json.dumps(payload))
                self_test.assertNotIn('SECOND EXCLUDED', json.dumps(payload))
                rule = 'direct' if payload['section']['title'] == 'Copy' else 'custom'
                return json.dumps({'routes':[{'source':'a','head':0,'rule':rule,'instruction':'expand' if rule == 'custom' else ''}]})
        self_test = self
        refs = [{'id':'a','name':'first.docx','revision':'rev1'}, {'id':'b','name':'second.docx','revision':'rev2'}]
        result = plan_contexts({'a':first,'b':second}, refs, 'use only first section', Service())
        self.assertEqual(len(calls), 3)
        self.assertEqual([r['id'] for r in result['snapshots']], ['a'])
        self.assertEqual(result['context'], [{'source':'a','heads':[0]}])
        for section, rule in zip(result['sections'], ['direct', 'custom']):
            self.assertTrue(section['evidence'])
            self.assertTrue(all(e['source_id'] == 'a' and e['head'] == 0 and e['rule'] == rule for e in section['evidence']))
            self.assertIn('FIRST ALLOWED', ' '.join(e['quote'] for e in section['evidence']))
            self.assertNotIn('FIRST EXCLUDED', ' '.join(e['quote'] for e in section['evidence']))

    def test_second_level_cannot_escape_first_level(self):
        source = remake(SRC, [heading('Included'), paragraph('one'), heading('Excluded'), paragraph('two')])
        class Service:
            authorize = None
            def chat(self, system, content):
                payload = json.loads(content)
                if 'documents' in payload:
                    return json.dumps({'title':'Result','context':[{'source':'a','heads':[0]}], 'sections':[{'title':'Result'}]})
                return json.dumps({'routes':[{'source':'a','head':1,'rule':'direct','instruction':''}]})
        with self.assertRaises(ValueError):
            plan_contexts({'a':source}, [{'id':'a','name':'a.docx','revision':'r'}], 'one section', Service())
