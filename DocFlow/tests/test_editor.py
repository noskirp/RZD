import tempfile
import time
from unittest import TestCase
from docflow.server import app_factory
from fastapi.testclient import TestClient
from test_pipeline import doc, SRC, TEMPLATE


class EditorTests(TestCase):
    def test_different_blocks_can_save_from_same_base_revision(self):
        with tempfile.TemporaryDirectory() as folder, TestClient(app_factory(folder)) as c:
            t=c.post('/api/docs',files={'file':('template.docx',doc(TEMPLATE).bytes())}).json()
            url='/api/docs/'+t['id']+'/editor'
            state=c.get(url).json()
            editable=[b for b in state['blocks'] if b['editable']]
            for block,value in zip(editable[:2],['Первый блок','Второй блок']):
                result=c.put(url,json={'revision':0,'block':block['id'],'text':value})
                self.assertEqual(result.status_code,200)
            self.assertIn('Первый блок',str(c.get(url).json()))
            self.assertIn('Второй блок',str(c.get(url).json()))
    def test_generated_fragment_opens_immutable_original_quote(self):
        with tempfile.TemporaryDirectory() as folder, TestClient(app_factory(folder)) as c:
            s=c.post('/api/docs',files={'file':('source.docx',doc(SRC).bytes())}).json()
            t=c.post('/api/docs',files={'file':('template.docx',doc(TEMPLATE).bytes())}).json()
            job=c.post('/api/jobs',json={'sources':[s['id']],'template':t['id'],
                'links':[{'source':s['id'],'head':0,'target':0}]}).json()['id']
            for _ in range(200):
                row=next(j for j in c.get('/api/jobs').json() if j['id']==job)
                if row['status'] in ('done','error'): break
                time.sleep(.01)
            self.assertEqual(row['status'],'done')
            output=c.post('/api/jobs/'+job+'/edit').json()
            view=c.get('/api/docs/'+output['id']+'/editor').json()
            entry=view['audit'][0]
            self.assertTrue(entry['output_blocks'])
            evidence=entry['evidence'][0]
            self.assertEqual(c.delete('/api/jobs/'+job).status_code,409)
            params={'revision':evidence['source_revision'],'head':evidence['head'],'item':evidence['item'],
                    'start':evidence['start'],'end':evidence['end']}
            quote=c.get('/api/docs/'+s['id']+'/evidence',params=params)
            self.assertEqual(quote.status_code,200)
            self.assertEqual(quote.json()['quote'],evidence['quote'])
            c.cookies.clear()
            self.assertEqual(c.get('/api/docs/'+s['id']+'/evidence',params=params).status_code,404)

    def test_edit_export_and_conflict_preserves_objects(self):
        with tempfile.TemporaryDirectory() as folder, TestClient(app_factory(folder)) as c:
            s = c.post('/api/docs',files={'file':('source.docx',doc(SRC).bytes())}).json()
            t = c.post('/api/docs',files={'file':('template.docx',doc(TEMPLATE).bytes())}).json()
            r = c.get('/api/docs/'+t['id']+'/editor')
            self.assertEqual(r.status_code,200)
            state = r.json()
            heading = next(b for b in state['blocks'] if b['editable'] and b['heading'])
            self.assertEqual(c.put('/api/docs/'+t['id']+'/editor',
                json={'revision':0,'block':heading['id'],'text':''}).status_code,400)
            block = next(b for b in state['blocks'] if b['editable'] and not b['heading'])
            url = '/api/docs/'+t['id']+'/editor'
            update = {'revision':0,'block':block['id'],'text':'Исправленный текст'}
            self.assertEqual(c.put(url,json=update).status_code,200)
            self.assertEqual(c.put(url,json=update).status_code,409)
            self.assertIn('Исправленный текст',str(c.get(url).json()))
            self.assertEqual(c.get(url+'/file').status_code,200)
            self.assertEqual(c.post(url+'/restore/0',json={'revision':1}).status_code,200)
            self.assertNotIn('Исправленный текст',str(c.get(url).json()))
