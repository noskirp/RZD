import tempfile
from unittest import TestCase, mock
from fastapi.testclient import TestClient
from docflow.server import app_factory
from docflow.word import Word, paragraph, text, w
from test_pipeline import doc, remake, heading, SRC


class DocxEditorTests(TestCase):
    def test_roundtrip_conflict_history_and_objects(self):
        original = doc(SRC)
        changed = doc(SRC)
        changed.body.insert(1, paragraph('Редактор SuperDoc сохранил DOCX'))
        with tempfile.TemporaryDirectory() as folder, mock.patch('docflow.server.Storage.queue_index'), TestClient(app_factory(folder)) as c:
            ident=c.post('/api/docs',files={'file':('source.docx',original.bytes())}).json()['id']
            url='/api/docs/'+ident+'/editor'
            c.get(url)
            response=c.put(url+'/docx?revision=0',files={'file':('edited.docx',changed.bytes())})
            self.assertEqual(response.status_code,200,response.text)
            self.assertEqual(response.json()['revision'],1)
            output=Word(c.get(url+'/file').content)
            self.assertIn('Редактор SuperDoc',text(output.body))
            self.assertEqual(len(list(output.body.iter(w('drawing')))),1)
            for name,data in original.parts.items():
                if name.startswith('word/media/'):
                    self.assertEqual(output.parts[name],data)
            self.assertEqual(c.put(url+'/docx?revision=0',files={'file':('edited.docx',original.bytes())}).status_code,409)
            self.assertEqual(c.put(url+'/docx?revision=1',files={'file':('bad.docx',b'bad')}).status_code,400)
            self.assertEqual(c.get(url).json()['revision'],1)
            # Any version is readable for preview without changing the current one.
            self.assertNotIn('Редактор SuperDoc',text(Word(c.get(url+'/file?revision=0').content).body))
            self.assertIn('Редактор SuperDoc',text(Word(c.get(url+'/file?revision=1').content).body))
            self.assertEqual(c.get(url+'/file?revision=7').status_code,404)
            self.assertEqual(c.get(url).json()['revision'],1)
            self.assertEqual(c.post(url+'/restore/0',json={'revision':1}).status_code,200)
            self.assertNotIn('Редактор SuperDoc',text(Word(c.get(url+'/file').content).body))
            c.cookies.clear()
            self.assertEqual(c.put(url+'/docx?revision=2',files={'file':('edited.docx',changed.bytes())}).status_code,404)

    def test_upload_and_asset_are_the_default_ui(self):
        with tempfile.TemporaryDirectory() as folder, TestClient(app_factory(folder)) as c:
            html=c.get('/').text
            self.assertIn('/superdoc-editor.js',html)
            self.assertIn('/vendor/superdoc/superdoc.min.js',html)

    def test_project_reader_cannot_upload_a_revision(self):
        with tempfile.TemporaryDirectory() as folder, mock.patch('docflow.server.Storage.queue_index'), TestClient(app_factory(folder)) as c:
            c.post('/api/auth/register',json={'login':'owner','password':'long-password'})
            project=c.post('/api/projects',json={'name':'Editor ACL'}).json()['id']
            ident=c.post('/api/docs',files={'file':('source.docx',doc(SRC).bytes())}).json()['id']
            owner=dict(c.cookies)
            c.post('/api/auth/register',json={'login':'reader','password':'long-password'})
            reader=dict(c.cookies)
            c.cookies.clear();c.cookies.update(owner)
            c.put('/api/projects/'+project+'/members/reader',json={'role':'reader'})
            c.cookies.clear();c.cookies.update(reader);c.post('/api/projects/'+project+'/select')
            self.assertEqual(c.get('/api/docs/'+ident+'/editor').status_code,200)
            response=c.put('/api/docs/'+ident+'/editor/docx?revision=0',files={'file':('edited.docx',doc(SRC).bytes())})
            self.assertEqual(response.status_code,403,response.text)
            self.assertEqual(c.get('/api/docs/'+ident+'/editor').json()['revision'],0)


class BrokenPartsTests(TestCase):
    def test_broken_styles_or_numbering_is_a_clear_400_not_500(self):
        import io, zipfile
        def broken(part):
            source, target = io.BytesIO(doc(SRC).bytes()), io.BytesIO()
            with zipfile.ZipFile(source) as zin, zipfile.ZipFile(target, 'w') as zout:
                names = [i.filename for i in zin.infolist()]
                for item in zin.infolist():
                    zout.writestr(item, b'<w:broken' if item.filename == part else zin.read(item))
                if part not in names:
                    zout.writestr(part, b'<w:broken')
            return target.getvalue()
        with tempfile.TemporaryDirectory() as folder, mock.patch('docflow.server.Storage.queue_index'), \
                TestClient(app_factory(folder), raise_server_exceptions=False) as c:
            for part in ('word/styles.xml', 'word/numbering.xml'):
                response = c.post('/api/docs', files={'file': ('broken.docx', broken(part))})
                self.assertEqual(response.status_code, 400, (part, response.text))
                self.assertIn('повреждён', response.json()['detail'])
            ident = c.post('/api/docs', files={'file': ('ok.docx', doc(SRC).bytes())}).json()['id']
            url = '/api/docs/'+ident+'/editor'
            c.get(url)
            saved = c.put(url+'/docx?revision=0', files={'file': ('edited.docx', broken('word/styles.xml'))})
            self.assertEqual(saved.status_code, 400, saved.text)
