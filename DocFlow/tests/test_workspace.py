import tempfile
import os
from urllib.parse import urlparse, parse_qs
from unittest.mock import patch
from unittest import TestCase
from fastapi.testclient import TestClient
from docflow.server import app_factory


class WorkspaceTests(TestCase):
    def test_yandex_login_requires_matching_state(self):
        with patch.dict(os.environ, {'YANDEX_CLIENT_ID':'test-client', 'YANDEX_CLIENT_SECRET':'secret', 'YANDEX_REDIRECT_URI':'http://localhost/api/auth/yandex/callback'}):
            with tempfile.TemporaryDirectory() as folder, TestClient(app_factory(folder), base_url='http://localhost') as client:
                response = client.get('/api/auth/yandex', follow_redirects=False)
                self.assertEqual(response.status_code, 302)
                self.assertIn('code_challenge=', response.headers['location'])
                self.assertEqual(client.get('/api/auth/yandex/callback?code=x&state=wrong').status_code, 400)

    def test_yandex_login_creates_and_reuses_account(self):
        with patch.dict(os.environ, {'YANDEX_CLIENT_ID':'test-client', 'YANDEX_CLIENT_SECRET':'secret', 'YANDEX_REDIRECT_URI':'http://localhost/api/auth/yandex/callback'}):
            with tempfile.TemporaryDirectory() as folder, TestClient(app_factory(folder), base_url='http://localhost') as client:
                with patch('docflow.workspace.httpx.Client') as http:
                    remote = http.return_value.__enter__.return_value
                    remote.post.return_value.json.return_value = {'access_token':'token'}
                    remote.get.return_value.json.return_value = {'id':'yandex-user'}
                    def sign_in():
                        start = client.get('/api/auth/yandex', follow_redirects=False)
                        state = parse_qs(urlparse(start.headers['location']).query)['state'][0]
                        return client.get('/api/auth/yandex/callback', params={'code':'code', 'state':state}, follow_redirects=False)
                    self.assertEqual(sign_in().status_code, 303)
                    first = client.get('/api/auth/me').json()['id']
                    client.post('/api/auth/logout')
                    self.assertEqual(sign_in().status_code, 303)
                    self.assertEqual(client.get('/api/auth/me').json()['id'], first)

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
