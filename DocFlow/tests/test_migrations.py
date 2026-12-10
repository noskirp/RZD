import sqlite3
import subprocess
import sys
import tempfile
from contextlib import closing
from pathlib import Path
from unittest import TestCase

from docflow.server import Storage, SCHEMA_VERSION
from docflow.server import app_factory
from fastapi.testclient import TestClient


ROOT = Path(__file__).resolve().parents[1]
TABLES = {'docs','jobs','document_index','vectors','users','sessions',
          'projects','members','project_state','drafts','editor_origins',
          'evidence','evidence_current','evidence_fts','plans'}


class MigrationTests(TestCase):
    def test_storage_identity_survives_restart_and_expired_cookie_is_cleared(self):
        with tempfile.TemporaryDirectory() as path:
            with TestClient(app_factory(path)) as client:
                config=client.get('/api/config').json()
                self.assertTrue(config['storage_id'])
                self.assertTrue(config['empty'])
                client.cookies.set('docflow_auth','expired-session')
                response=client.get('/api/auth/me')
                self.assertEqual(response.status_code,401)
                self.assertIn('docflow_auth=',response.headers.get('set-cookie',''))
            with TestClient(app_factory(path)) as client:
                self.assertEqual(client.get('/api/config').json()['storage_id'],config['storage_id'])

    def test_complete_schema_created_before_cleanup_and_preserved_on_restart(self):
        with tempfile.TemporaryDirectory() as path:
            store = Storage(path,1,30)
            try:
                with store.db() as db:
                    names={r['name'] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                    self.assertTrue(TABLES <= names, TABLES-names)
                    self.assertEqual(db.execute('PRAGMA user_version').fetchone()[0],SCHEMA_VERSION)
                    db.execute('INSERT INTO projects VALUES(?,?,?)',('sample','Тест',0))
            finally:
                store.close()
            store=Storage(path,1,30)
            try:
                with store.db() as db:
                    self.assertEqual(db.execute('SELECT name FROM projects WHERE id=?',('sample',)).fetchone()['name'],'Тест')
                    self.assertEqual(db.execute('PRAGMA integrity_check').fetchone()[0],'ok')
            finally:
                store.close()

    def test_migration_cli_exits_without_starting_server(self):
        with tempfile.TemporaryDirectory() as path:
            command=[sys.executable,str(ROOT/'run.py'),'--data',path,'--migrate-only']
            for _ in range(2):
                result=subprocess.run(command,cwd=ROOT,capture_output=True,timeout=20)
                self.assertEqual(result.returncode,0,result.stderr.decode(errors='replace'))
                self.assertIn(b'schema_version',result.stdout)
            with closing(sqlite3.connect(Path(path)/'catalog.sqlite3')) as db:
                self.assertEqual(db.execute('PRAGMA user_version').fetchone()[0],SCHEMA_VERSION)
                self.assertEqual(db.execute('SELECT COUNT(*) FROM users').fetchone()[0],0)

    def test_future_schema_is_rejected_without_modification(self):
        with tempfile.TemporaryDirectory() as path:
            with closing(sqlite3.connect(Path(path)/'catalog.sqlite3')) as db:
                db.execute('PRAGMA user_version=999')
            store=None
            try:
                with self.assertRaisesRegex(ValueError,'999'):
                    store=Storage(path,1,30)
            finally:
                if store:
                    store.close()
            with closing(sqlite3.connect(Path(path)/'catalog.sqlite3')) as db:
                self.assertEqual(db.execute('PRAGMA user_version').fetchone()[0],999)
