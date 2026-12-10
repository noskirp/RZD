import threading
import time
from concurrent.futures import ThreadPoolExecutor
from unittest import TestCase, mock

from docflow.ai import Service, facts_match, ReviewRejected
from docflow.pipeline import build
from docflow.word import Word
from test_pipeline import doc, link, SRC, TEMPLATE, remake, heading
from docflow.word import paragraph


class GenerationContract(TestCase):
    def test_slow_first_chunk_does_not_block_replacement_work(self):
        fifth = threading.Event()
        source = remake(SRC,[heading('Источник'),*[paragraph(str(i)+'а'*3499) for i in range(6)]])
        def rewrite(value,*args):
            number=int(value[0])
            if number==0:
                self.assertTrue(fifth.wait(3),'Очередь остановилась за первым чанком')
            if number==4:
                fifth.set()
            return 'Фрагмент '+str(number)
        with mock.patch('docflow.pipeline.reviewed',side_effect=rewrite):
            data,_,_=build({'s':source},doc(TEMPLATE),[link(rule='custom',instruction='Редактура')],Service())
        values=[x.value for x in Word(data).groups[0] if x.kind=='text' and x.value.startswith('Фрагмент ')]
        self.assertEqual(values,['Фрагмент '+str(i) for i in range(6)])
    def test_numeric_changes_are_rejected(self):
        self.assertFalse(facts_match('Скорость 18 стр/мин, лоток 250 листов.',
                                     'Скорость 26 стр/мин, лоток 250 листов.'))
        self.assertFalse(facts_match('Температура -10 °C.', 'Температура +10 °C.'))
        self.assertTrue(facts_match('Задержка 10 мс. Задержка 10 мс.',
                                    'Задержка 10 мс.'))

    def test_rejected_candidate_is_only_in_audit(self):
        def reject(*args):
            raise ReviewRejected('Число изменено', 'НЕПОДТВЕРЖДЕННЫЙ ТЕКСТ')
        with mock.patch('docflow.pipeline.reviewed', side_effect=reject):
            data, warnings, audit = build({'s': doc(SRC)}, doc(TEMPLATE),
                                         [link(0, 0, rule='shorten')], Service())
        self.assertNotIn('НЕПОДТВЕРЖДЕННЫЙ ТЕКСТ', str(Word(data).groups))
        self.assertEqual(audit[0]['candidate'], 'НЕПОДТВЕРЖДЕННЫЙ ТЕКСТ')
        self.assertEqual(audit[0]['status'], 'rejected')
        self.assertTrue(warnings)

    def test_direct_transfer_records_exact_input_location(self):
        _, _, audit = build({'s': doc(SRC)}, doc(TEMPLATE), [link(0, 0)], Service())
        evidence = audit[0]['evidence'][0]
        self.assertEqual(evidence['source_id'], 's')
        self.assertEqual(evidence['head'], 0)
        self.assertEqual(evidence['item'], 0)
        self.assertTrue(evidence['quote'])
        self.assertEqual(audit[0]['status'], 'direct')

    def test_shared_http_limit_across_service_instances(self):
        from docflow.ai import RequestLimiter
        limiter = RequestLimiter(2)
        lock = threading.Lock()
        active = maximum = 0
        def send(*args, **kwargs):
            nonlocal active, maximum
            with lock:
                active += 1
                maximum = max(maximum, active)
            time.sleep(.025)
            with lock:
                active -= 1
            return mock.Mock(status_code=200, json=lambda: {'ok': True})
        services = [Service('http://localhost/v1', limiter=limiter) for _ in range(8)]
        with mock.patch('httpx.Client.request', side_effect=send):
            with ThreadPoolExecutor(max_workers=8) as pool:
                list(pool.map(lambda s: s.request('POST', 'chat/completions'), services))
        self.assertEqual(maximum, 2)
