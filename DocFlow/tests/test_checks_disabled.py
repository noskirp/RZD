import json
from unittest import TestCase, mock

from docflow.ai import reviewed, Service
from docflow.pipeline import build
from docflow.orchestration_runs import route_fragments
from docflow import retrieval
from test_pipeline import doc, remake, heading, link, SRC, TEMPLATE
from docflow.word import paragraph


class DisabledChecks(TestCase):
    def test_all_rewrite_rules_keep_changed_facts_and_lists_without_review(self):
        for rule in ('shorten', 'expand', 'custom'):
            with self.subTest(rule=rule):
                svc = mock.Mock()
                svc.chat.side_effect = ['New text: 99 MPa.', AssertionError('Reviewer was called')]
                with mock.patch('docflow.ai.fact_differences', side_effect=AssertionError('Fact checker was called')):
                    self.assertEqual(reviewed('– Давление 10 МПа.\n– Проверить.', rule, 'Explain freely', svc), 'New text: 99 MPa.')
                svc.chat.assert_called_once()

    def test_build_does_not_run_format_checker_or_claim_semantic_review(self):
        svc = mock.Mock()
        svc.chat.return_value = 'Переработанный текст.'
        with mock.patch('docflow.pipeline.check_format', side_effect=AssertionError('Format checker was called')):
            _, _, audit = build({'s': doc(SRC)}, doc(TEMPLATE), [link(rule='custom', instruction='Rewrite')], svc)
        self.assertEqual(audit[0]['status'], 'generated')
        self.assertEqual(audit[0]['checks'], [])

    def test_selective_router_keeps_its_selection_decision(self):
        source = remake(SRC, [heading('Источник'), paragraph('Давление 10 МПа.')])
        section = dict(title='Обзор', goal='Explain freely', questions=[], evidence=[dict(source_id='s', item=1, head=0, start=0, end=16, quote='Давление 10 МПа.', name='source.docx')])
        svc = mock.Mock()
        svc.chat.return_value = json.dumps(dict(routes=[], skip=[0]))
        result = route_fragments({'s': source}, dict(request='Explain every topic', scope='', subject=''), section, svc)
        self.assertEqual(result[0]['rule'], 'skip')
        self.assertEqual(result[0]['instruction'], '')

    def test_product_filter_does_not_discard_matching_text(self):
        import tempfile
        from docflow.server import Storage
        source = remake(SRC, [heading('М-120 Pro'), paragraph('Скорость 26 страниц.')])
        with tempfile.TemporaryDirectory() as folder:
            store = Storage(folder, 1, 30)
            try:
                with mock.patch.object(store, 'queue_index'):
                    entry = store.add('alice', 'source.docx', source.bytes())
                with mock.patch('docflow.retrieval.vectors', side_effect=RuntimeError('offline')):
                    retrieval.index(store, entry['id'], source)
                    self.assertTrue(retrieval.search(store, 'alice', [entry['id']], 'Скорость', subject='М-120')['results'])
                    fallback = retrieval.search(store, 'alice', [entry['id']], 'nothingmatches', limit=1)
                    self.assertEqual(fallback['results'], [])
            finally:
                store.close()
