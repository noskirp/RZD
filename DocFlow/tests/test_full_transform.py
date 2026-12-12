import json
import tempfile
import time
from unittest import TestCase, mock

from fastapi.testclient import TestClient
from lxml import etree as E

from docflow.ai import Service
from docflow.server import app_factory
from docflow.word import Word, paragraph, text, w
from docflow.orchestration_runs import ProductPlan, full_source
from test_pipeline import remake, heading, SRC


class FullTransform(TestCase):
    def test_adapter_materializes_list_markers_with_original_citations(self):
        value = 'List source step.'
        p = paragraph(value)
        numbering = E.SubElement(p[0], w('numPr'))
        E.SubElement(numbering, w('numId'), {w('val'): '1'})
        source = remake(SRC, [p])
        view, locations = full_source(source, 'source.docx', transform=True)
        self.assertNotEqual(view.groups[0][0].value, value)
        self.assertTrue(view.groups[0][0].value.endswith(value))
        self.assertEqual(locations[0]['quote'], value)

    def test_adapter_keeps_long_unheaded_text_and_every_source_address(self):
        value = ('Source text with enough words to cross the generator batch boundary. ' * 120) + 'TAILTEXT'
        source = remake(SRC, [paragraph(value)])
        view, locations = full_source(source, 'source.docx', transform=True)
        self.assertEqual(view.groups[0][0].kind, 'text')
        self.assertEqual(view.groups[0][0].value, value)
        self.assertEqual(locations[0]['quote'], value)
        self.assertEqual(locations[0]['end'], len(value))
        direct, _ = full_source(source, 'source.docx')
        self.assertEqual(direct.groups[0][0].kind, 'figure')

    def test_full_transform_does_not_require_invented_sections(self):
        plan = ProductPlan.model_validate(dict(mode='transform_full', title='Translation', source_ids=['first']))
        self.assertEqual(plan.sections, [])

    def wait(self, client, path, statuses):
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            value = client.get(path).json()
            if value['status'] in statuses:
                return value
            time.sleep(.01)
        self.fail(str(value))

    def test_expand_first_document_uses_all_prose_without_search(self):
        request = 'перенеси только первый документ, расширив его в 2 раза'
        paragraphs = ['Preamble FIRST_ONLY.'] + ['Topic %s has source information.' % i for i in range(14)]
        table = E.Element(w('tbl'))
        E.SubElement(E.SubElement(table, w('tr')), w('tc')).append(paragraph('TABLE_VALUE'))
        nodes = [paragraph(paragraphs[0])]
        for i, value in enumerate(paragraphs[1:]):
            nodes.extend([heading('Heading %s' % i), paragraph(value)])
        nodes.extend([paragraph('Таблица 1 – Параметры'), table, paragraph('Final source paragraph.'),
                      paragraph('LONGWORD ' * 1200 + 'LONGTAIL')])
        listed = paragraph('List source step.')
        numbering = E.SubElement(listed[0], w('numPr'))
        E.SubElement(numbering, w('numId'), {w('val'): '1'})
        nodes.append(listed)
        first = remake(SRC, nodes)
        second = remake(SRC, [heading('Other document'), paragraph('SECOND_ONLY')])
        generated = []

        def chat(svc, system, content):
            payload = json.loads(content)
            if 'documents' in payload:
                self.assertIn('transform_full', system)
                chosen = next(i for i, d in payload['documents'].items() if d['position'] == 1)
                return json.dumps(dict(mode='transform_full', title='Expanded document', source_ids=[chosen]))
            self.assertIn('source', payload)
            self.assertEqual(payload['rule'], request)
            generated.append(payload['source'])
            return '\n'.join(line + ' ' + line for line in payload['source'].splitlines())

        with tempfile.TemporaryDirectory() as folder, mock.patch('docflow.server.Storage.queue_index'), mock.patch('docflow.retrieval.search', side_effect=AssertionError('Full transformation must not search')), mock.patch('docflow.retrieval.index', side_effect=AssertionError('Full transformation must not index')), mock.patch('docflow.orchestration_runs.route_fragments', side_effect=AssertionError('Full transformation must not select fragments')), mock.patch.object(Service, 'chat', chat), TestClient(app_factory(folder)) as client:
            ids = []
            for name, source in [('99_first.docx', first), ('01_second.docx', second)]:
                response = client.post('/api/docs', files={'file': (name, source.bytes())})
                self.assertEqual(response.status_code, 200, response.text)
                ids.append(response.json()['id'])
            config = dict(base='http://localhost/v1', model='fixture')
            response = client.post('/api/orchestrations', json=dict(sources=ids[:1], mode='transform_full', request=request, service=config))
            self.assertEqual(response.status_code, 202, response.text)
            path = '/api/orchestrations/' + response.json()['id']
            ready = self.wait(client, path, ('ready', 'error'))
            self.assertEqual(ready['status'], 'ready', ready)
            self.assertEqual(ready['plan']['source_ids'], ids[:1])
            self.assertEqual(ready['plan']['mode'], 'transform_full')
            self.assertTrue(ready['plan']['sections'][0]['evidence'])
            response = client.post(path + '/run', json=dict(service=config))
            self.assertEqual(response.status_code, 202, response.text)
            job = response.json()['id']
            finished = self.wait(client, path, ('done', 'error'))
            self.assertEqual(finished['status'], 'done', finished)
            output = Word(client.get('/api/jobs/' + job + '/file').content)
            value = text(output.body)
            for original in paragraphs + ['Final source paragraph.']:
                self.assertEqual(value.count(original), 2)
                self.assertEqual('\n'.join(generated).count(original), 1)
            self.assertNotIn('SECOND_ONLY', value)
            self.assertEqual(value.count('LONGWORD'), 2400)
            self.assertEqual(value.count('LONGTAIL'), 2)
            self.assertEqual('\n'.join(generated).count('LONGWORD'), 1200)
            listed_input = next(line for chunk in generated for line in chunk.splitlines() if 'List source step.' in line)
            self.assertRegex(listed_input, r'^(?:\d|[•–-])')
            self.assertEqual(len(output.body.findall(w('tbl'))), 1)
            self.assertEqual(value.count('TABLE_VALUE'), 1)
            self.assertNotIn('Heading 0', '\n'.join(generated))
            self.assertNotIn('Таблица 1', '\n'.join(generated))
            self.assertLess(value.index('Topic 0 '), value.index('Topic 13 '))
            audit = client.get('/api/jobs/' + job + '/audit').json()['fragments']
            self.assertTrue(any(r['status'] == 'generated' for r in audit))
            for record in audit:
                for evidence in record['evidence']:
                    self.assertEqual(evidence['source_id'], ids[0])
                    params = dict(revision=evidence['source_revision'], head=evidence['head'], item=evidence['item'], location=evidence['location'], start=evidence['start'], end=evidence['end'])
                    actual = client.get('/api/docs/' + ids[0] + '/evidence', params=params)
                    self.assertEqual(actual.status_code, 200, actual.text)
                    self.assertEqual(actual.json()['quote'], evidence['quote'])
