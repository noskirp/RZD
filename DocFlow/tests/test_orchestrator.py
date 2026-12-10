import tempfile
from unittest import TestCase
from fastapi.testclient import TestClient
from docflow.server import app_factory
from docflow.word import Word


class OrchestratorTests(TestCase):
    def test_builtin_template_and_offline_plan(self):
        with tempfile.TemporaryDirectory() as path,TestClient(app_factory(path)) as c:
            r=c.post('/api/templates',json={'profile':'re-draft'})
            self.assertEqual(r.status_code,200)
            template=r.json()
            self.assertTrue(template['headers'])
            self.assertIn('Использование',str(template['headers']))
            r=c.post('/api/plans',json={'sources':[template['id']],'request':''})
            self.assertEqual(r.status_code,200)
            plan=r.json()
            self.assertTrue(plan['sections'])
            self.assertTrue(plan['template']['id'])
            self.assertTrue(Word(c.get('/api/docs/'+plan['template']['id']+'/editor/file').content).headers)
