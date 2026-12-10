from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from fastapi.testclient import TestClient
from lxml import etree as E
from docflow.server import app_factory
from docflow.word import Word,paragraph,w,dump
from test_pipeline import remake,heading,SRC


class DocumentContentTests(TestCase):
    def test_heading_insertion_and_restore_remap_project_links(self):
        with TemporaryDirectory() as path,patch('docflow.server.Storage.queue_index'),TestClient(app_factory(path)) as c:
            c.post('/api/auth/register',json={'login':'editor','password':'long-password'})
            project=c.post('/api/projects',json={'name':'Проект'}).json()['id']
            source=self.document(c);ident=self.document(c)
            c.put('/api/projects/'+project+'/state',json={'revision':0,'state':{
                'sources':[source],'target':ident,'links':[{'source':source,'head':0,'target':0}]}})
            url='/api/docs/'+ident+'/editor'
            current=c.get(url).json()
            blocks=[{'id':b['id'],'text':b['text'] if b['editable'] else None,'level':b['heading']['level'] if b['heading'] else 0} for b in current['blocks']]
            blocks.insert(0,{'id':'n-'+'b'*32,'text':'Новый раздел','level':2})
            saved=c.put(url+'/content',json={'revision':0,'blocks':blocks})
            self.assertEqual(saved.status_code,200,saved.text)
            self.assertEqual(c.get('/api/projects/'+project+'/state').json()['state']['links'][0]['target'],1)
            restored=c.post(url+'/restore/0',json={'revision':1})
            self.assertEqual(restored.status_code,200,restored.text)
            self.assertEqual(c.get('/api/projects/'+project+'/state').json()['state']['links'][0]['target'],0)

    def document(self,c):
        table=E.Element(w('tbl'))
        E.SubElement(E.SubElement(table,w('tr')),w('tc')).append(paragraph('Защищённая ячейка'))
        data=remake(SRC,[heading('Раздел'),paragraph('Альфа'),paragraph('Бета'),table]).bytes()
        return c.post('/api/docs',files={'file':('document.docx',data)}).json()['id']

    def test_merge_and_insert_across_paragraphs_preserves_xml_and_stable_ids(self):
        with TemporaryDirectory() as path,patch('docflow.server.Storage.queue_index'),TestClient(app_factory(path)) as c:
            ident=self.document(c)
            url='/api/docs/'+ident+'/editor'
            state=c.get(url).json()
            first,alpha,beta,table=state['blocks']
            updated=[{'id':first['id'],'text':first['text'],'level':1},
                     {'id':alpha['id'],'text':'Альфа и Бета','parents':[alpha['id'],beta['id']]},
                     {'id':'n-'+'a'*32,'text':'Новый абзац'},
                     {'id':table['id']}]
            result=c.put(url+'/content',json={'revision':0,'blocks':updated})
            self.assertEqual(result.status_code,200,result.text)
            current=c.get(url).json()
            self.assertEqual([b['id'] for b in current['blocks']],[b['id'] for b in updated])
            self.assertIn('Альфа и Бета',str(current))
            output=Word(c.get(url+'/file').content)
            self.assertEqual([i.value for i in output.groups[0] if i.kind=='text'],['Альфа и Бета','Новый абзац'])
            self.assertEqual(len(output.body.findall(w('tbl'))),1)
            self.assertIn('Защищённая ячейка',str(current))
            self.assertEqual(c.put(url+'/content',json={'revision':0,'blocks':updated}).status_code,409)
            original=[{'id':b['id'],'text':b['text'] if b['editable'] else None,'level':1 if b['heading'] else 0} for b in state['blocks']]
            undo=c.put(url+'/content',json={'revision':1,'blocks':original})
            self.assertEqual(undo.status_code,200,undo.text)
            self.assertIn('Бета',str(c.get(url).json()))

    def test_protected_objects_cannot_be_deleted_or_duplicated(self):
        with TemporaryDirectory() as path,patch('docflow.server.Storage.queue_index'),TestClient(app_factory(path)) as c:
            ident=self.document(c)
            url='/api/docs/'+ident+'/editor'
            blocks=c.get(url).json()['blocks']
            data=[{'id':b['id'],'text':b['text'],'level':1 if b['heading'] else 0} for b in blocks if b['editable']]
            self.assertEqual(c.put(url+'/content',json={'revision':0,'blocks':data}).status_code,400)
            self.assertEqual(c.get(url).json()['revision'],0)
