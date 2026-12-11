"""Acceptance checks for durable job state and failure before publication."""
import json
from pathlib import Path
from threading import Event
import time
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from fastapi.testclient import TestClient
from lxml import etree as E
from docflow.word import Word, paragraph, w
from docflow.pipeline import Service, build
from docflow.server import app_factory
from test_pipeline import doc, link, remake, heading, SRC, TEMPLATE, endpoint, completion

class Boundaries(unittest.TestCase):
    def test_section_properties_stay_after_insert(self):
        p = paragraph('Исходный текст шаблона')
        E.SubElement(p[0], w('sectPr'))
        t = remake(TEMPLATE, [heading('Цель'), p, heading('Далее')])
        output, _, _ = build({'s': doc(SRC)}, t, [link()], Service())
        d = Word(output)
        self.assertIsNotNone(d.nodes[d.headers[1]['pos'] - 1].find('.//' + w('sectPr')))
    def test_inline_break_after_insertion(self):
        p = paragraph('Уже имеющийся текст')
        E.SubElement(p[-1], w('br'), {w('type'): 'page'})
        t = remake(TEMPLATE, [heading('Цель'), p, heading('Далее')])
        output, _, _ = build({'s': doc(SRC)}, t, [link()], Service())
        d = Word(output)
        self.assertIsNotNone(d.nodes[d.headers[1]['pos'] - 1].find('.//' + w('br')))

class Acceptance(unittest.TestCase):
    def wait_job(self,c,ident):
        for _ in range(300):
            state = next((j for j in c.get('/api/jobs').json() if j['id'] == ident))
            if state['status'] in ('done', 'error'):
                return state
            time.sleep(0.02)
        self.fail('Истёк срок ожидания тестового задания.')
    def test_live_http_pipeline_and_fail_closed(self):
        rewrite='Редактор загрузит файлы DOCX в порядке переноса. Каждый раздел будет начинаться с абзаца со стилем заголовка. Редактор выберет итоговый шаблон. Существующий текст под целевым заголовком сохранится.'
        verdict = json.dumps({'ok': True, 'issues': []})
        with TemporaryDirectory() as tmp,TestClient(app_factory(tmp)) as c,endpoint([completion(rewrite),completion(verdict),completion(rewrite+' Срок 20 минут.'), completion(json.dumps({'ok': False, 'issues': ['Добавлено 20 минут']}))]) as (url,requests):
            c.get('/api/config')
            d = c.post('/api/demo').json()
            s = d['sources'][0]['id']
            t = d['target']['id']
            secret = 'test-only-key-unique'
            form={'sources':[s],'template':t,'links':[link(source=s,rule='custom',instruction='Будущее время.')],'service':{'base':url,'model':'fixture','token':secret}}
            good = c.post('/api/jobs', json=form).json()['id']
            self.assertEqual(self.wait_job(c, good)['status'], 'done')
            result = c.get(f'/api/jobs/{good}/file')
            self.assertIn('Редактор загрузит', str(Word(result.content).groups[0][1].value))
            bad = c.post('/api/jobs', json=form).json()['id']
            failed = self.wait_job(c, bad)
            self.assertEqual(failed['status'], 'done')
            self.assertTrue(any('20 минут' in warning for warning in failed['warnings']))
            self.assertEqual(c.get(f'/api/jobs/{bad}/file').status_code, 200)
            self.assertTrue((Path(tmp) / (bad + '.out')).exists())
            self.assertEqual(failed['rejected'], 1)
            for p in Path(tmp).iterdir():
                if p.is_file():
                    self.assertNotIn(secret.encode(), p.read_bytes())
            # A free-form rule may change literals, so the reviewer judges the added time limit.
            self.assertEqual(len(requests), 4)
            self.assertIn('добавлено: 20', json.loads(requests[3][1]['messages'][1]['content'])['local_check'][0])
    def test_queue_survives_browser_disconnect(self):
        entered = Event()
        release = Event()
        def paused(*args):
            entered.set()
            release.wait(timeout=5)
            return build(*args)
        with TemporaryDirectory() as tmp,TestClient(app_factory(tmp,workers=1)) as c,patch('docflow.server.build',paused):
            c.get('/api/config')
            d = c.post('/api/demo').json()
            s = d['sources'][0]['id']
            form = {'sources': [s], 'template': d['target']['id'], 'links': [link(source=s)]}
            first = c.post('/api/jobs', json=form).json()['id']
            self.assertTrue(entered.wait(3))
            second = c.post('/api/jobs', json=form).json()['id']
            jobs = {j['id']: j for j in c.get('/api/jobs').json()}
            self.assertEqual(jobs[second]['status'], 'queued')
            self.assertEqual(jobs[second]['queue'], 1)
            self.assertEqual(c.delete('/api/jobs/' + first).status_code, 409)
            cookie = c.cookies.get('docflow_session')
            c.cookies.clear()
            release.set()
            self.assertEqual(c.get('/api/jobs').json(), [])
            c.cookies.clear()
            c.cookies.set('docflow_session', cookie)
            self.assertEqual(self.wait_job(c, second)['status'], 'done')
            self.assertEqual(self.wait_job(c, first)['status'], 'done')
if __name__ == '__main__':
    unittest.main()
