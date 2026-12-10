import tempfile
from unittest import TestCase
from fastapi.testclient import TestClient
from docflow.server import app_factory


class WorkspaceTests(TestCase):
    def test_project_roles_and_revocation(self):
        with tempfile.TemporaryDirectory() as folder, TestClient(app_factory(folder)) as owner:
            r = owner.post('/api/auth/register', json={'login':'owner','password':'long-password'})
            self.assertEqual(r.status_code, 200)
            project = owner.post('/api/projects', json={'name':'Каталог'}).json()['id']
            with TestClient(owner.app) as forged:
                forged.cookies.set('docflow_session',project)
                self.assertEqual(forged.get('/api/jobs').status_code,401)
            with TestClient(owner.app) as reader:
                self.assertEqual(reader.post('/api/auth/register', json={'login':'reader','password':'long-password'}).status_code, 200)
                self.assertEqual(reader.get('/api/projects').json(), [])
                self.assertEqual(owner.put(f'/api/projects/{project}/members/reader', json={'role':'reader'}).status_code, 200)
                self.assertEqual(reader.post(f'/api/projects/{project}/select').status_code, 200)
                self.assertEqual(reader.get('/api/jobs').status_code, 200)
                self.assertEqual(reader.post('/api/demo').status_code, 403)
                self.assertEqual(owner.delete(f'/api/projects/{project}/members/reader').status_code, 200)
                self.assertEqual(reader.get('/api/jobs').status_code, 403)
            self.assertEqual(owner.post('/api/auth/logout').status_code, 200)
            self.assertEqual(owner.get('/api/auth/me').status_code, 401)

    def test_login_does_not_grant_another_users_project(self):
        with tempfile.TemporaryDirectory() as folder, TestClient(app_factory(folder)) as client:
            client.post('/api/auth/register', json={'login':'alice','password':'long-password'})
            client.post('/api/projects', json={'name':'Закрытый'})
            client.post('/api/auth/logout')
            self.assertEqual(client.post('/api/auth/login', json={'login':'alice','password':'wrong-password'}).status_code, 401)
            self.assertEqual(client.post('/api/auth/login', json={'login':'alice','password':'long-password'}).status_code, 200)
            self.assertEqual(len(client.get('/api/projects').json()), 1)
