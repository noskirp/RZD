from contextlib import contextmanager
from copy import deepcopy
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from unittest import TestCase, mock
from zipfile import ZipFile
from io import BytesIO
import json, time, unittest
from lxml import etree as E
from fastapi.testclient import TestClient
from docflow.word import Word, Item, NS, w, q, WP, PIC, R, MAIN, dump, xml, paragraph, relfile, resolve, text
from docflow.ai import Service, plain, reviewed, TASKS, facts_match
from docflow.pipeline import build, batches, plan
from docflow.server import app_factory, Storage

EX = Path(__file__).resolve().parents[1] / 'examples'
SRC = 'Регламент.docx'
PARAMETERS = 'Параметры.docx'
TEMPLATE = 'Руководство.docx'
def doc(name):
    return Word((EX / name).read_bytes())
def link(head=0,target=0,source='s',**kw):
    return dict(source=source, head=head, target=target, **dict(rule='direct', instruction='', tables=True, figures=True) | kw)
def remake(base,nodes,styles=None):
    d = doc(base)
    body = d.body
    for e in list(body):
        body.remove(e)
    for e in nodes:
        body.append(e)
    body.append(E.Element(w('sectPr')))
    if styles is not None:
        d.parts['word/styles.xml'] = dump(styles)
    return Word(d.bytes())
def heading(t,style='Heading1'):
    p = paragraph(t)
    p[0].insert(0, E.Element(w('pStyle'), {w('val'): style}))
    return p

@mock.patch('docflow.checks.QUALITY_CHECKS_ENABLED', True)
class WordCases(TestCase):
    def test_build_formats_existing_text_and_imported_captions(self):
        def unformatted(value):
            p = paragraph(value)
            p.remove(p.find(w('pPr')))
            p.find('w:r/w:rPr/w:rFonts', NS).set(w('ascii'), 'Arial')
            p.find('w:r/w:rPr/w:sz', NS).set(w('val'), '40')
            return p
        table = deepcopy(doc(PARAMETERS).groups[0][1].value[-1])
        original_table = E.tostring(table, method='c14n', exclusive=True)
        source = remake(SRC, [heading('Источник'), unformatted('Таблица 1 – Параметры'), table])
        wrapper = E.Element(w('sdt'))
        E.SubElement(wrapper, w('sdtContent')).append(unformatted('Текст в элементе управления'))
        target = remake(TEMPLATE, [heading('Раздел'), unformatted('Текст шаблона'), wrapper])
        result, _, _ = build({'s': source}, target, [link()], Service())
        output = Word(result)
        for value in ('Раздел', 'Текст шаблона', 'Текст в элементе управления', 'Таблица 1 – Параметры'):
            with self.subTest(value=value):
                p = next(p for p in output.body.iter(w('p')) if text(p) == value)
                self.assertIsNotNone(p.find('w:pPr/w:jc', NS), 'Отсутствует оформление абзаца')
                self.assertEqual(p.find('w:pPr/w:jc', NS).get(w('val')), 'both')
                spacing = p.find('w:pPr/w:spacing', NS)
                self.assertEqual((spacing.get(w('line')), spacing.get(w('lineRule'))), ('360', 'exact'))
                self.assertEqual(p.find('w:pPr/w:ind', NS).get(w('firstLine')), '709')
                for run in p.iter(w('r')):
                    fonts = run.find('w:rPr/w:rFonts', NS)
                    self.assertEqual([fonts.get(w(k)) for k in ('ascii','hAnsi','eastAsia','cs')], ['Times New Roman'] * 4)
                    self.assertEqual(run.find('w:rPr/w:sz', NS).get(w('val')), '28')
                    self.assertEqual(run.find('w:rPr/w:szCs', NS).get(w('val')), '28')
        self.assertEqual(E.tostring(next(output.body.iter(w('tbl'))), method='c14n', exclusive=True), original_table)

    def test_build_rejects_nonconforming_format_before_publishing(self):
        target = remake(TEMPLATE, [heading('Раздел'), paragraph('Текст шаблона')])
        target.body[1].find('w:r/w:rPr/w:sz', NS).set(w('val'), '40')
        with mock.patch('docflow.pipeline.finalize'), self.assertRaisesRegex(ValueError, 'оформлен'):
            build({}, target, [], Service())

    def test_format_check_is_independent_of_paragraph_generator(self):
        from docflow.word import check_format
        target = remake(TEMPLATE, [paragraph('Текст')])
        broken_template = paragraph('')
        broken_template.find('w:r/w:rPr/w:sz', NS).set(w('val'), '40')
        target.body[0].find('w:r/w:rPr/w:sz', NS).set(w('val'), '40')
        with mock.patch('docflow.word.paragraph', return_value=broken_template):
            with self.assertRaisesRegex(ValueError, 'sz.*28.*40'):
                check_format(target)

    def test_format_check_rejects_each_broken_property_without_changing_document(self):
        from docflow.word import check_format
        cases = [('pPr/spacing', 'line', '240'), ('pPr/spacing', 'lineRule', 'auto'),
                 ('pPr/spacing', 'after', '120'), ('pPr/ind', 'firstLine', '0'),
                 ('pPr/ind', 'left', '100'), ('pPr/jc', 'val', 'left'),
                 ('r/rPr/rFonts', 'ascii', 'Arial'), ('r/rPr/rFonts', 'hAnsi', 'Arial'),
                 ('r/rPr/sz', 'val', '40'), ('r/rPr/szCs', 'val', '40')]
        for path, attribute, value in cases:
            for missing in (False, True):
                with self.subTest(path=path, attribute=attribute, missing=missing):
                    target = remake(TEMPLATE, [heading('Раздел'), paragraph('Текст с ошибкой')])
                    node = target.body[1].find('/'.join('w:'+tag for tag in path.split('/')), NS)
                    if missing:
                        node.getparent().remove(node)
                    else:
                        node.set(w(attribute), value)
                    before = Word(target.bytes()).parts
                    with self.assertRaisesRegex(ValueError, 'Текст с ошибкой'):
                        check_format(target)
                    self.assertEqual(Word(target.bytes()).parts, before)

    def test_build_checks_serialized_document(self):
        target = remake(TEMPLATE, [heading('Раздел'), paragraph('Текст')])
        damaged = remake(TEMPLATE, [heading('Раздел'), paragraph('Текст')])
        damaged.body[1].find('w:r/w:rPr/w:sz', NS).set(w('val'), '40')
        with mock.patch.object(target, 'bytes', return_value=damaged.bytes()):
            with self.assertRaisesRegex(ValueError, 'оформлен'):
                build({}, target, [], Service())

    def test_final_format_applies_to_headings_and_normalizes_dashes(self):
        h = heading('Раздел — проверка')
        rp = h.find('w:r/w:rPr', NS)
        rp.find('w:rFonts', NS).set(w('ascii'), 'Arial')
        rp.find('w:sz', NS).set(w('val'), '40')
        h.find('w:pPr/w:jc', NS).set(w('val'), 'center')
        table = deepcopy(doc(PARAMETERS).groups[0][1].value[-1])
        next(table.iter(w('t'))).text = 'Таблица — пример'
        target = remake(TEMPLATE, [h, paragraph('Текст шаблона'), table])
        next(target.body.iter(w('t'))).text = 'Раздел — проверка'
        result, _, _ = build({'s': doc(SRC)}, target, [link()], Service())
        output = Word(result)
        self.assertEqual(output.headers[0]['text'], 'Раздел – проверка')
        header = output.nodes[output.headers[0]['pos']]
        self.assertEqual(header.find('w:pPr/w:pStyle', NS).get(w('val')), 'Heading1')
        self.assertEqual(header.find('w:pPr/w:jc', NS).get(w('val')), 'both')
        self.assertEqual(header.find('w:r/w:rPr/w:rFonts', NS).get(w('ascii')), 'Times New Roman')
        self.assertEqual(header.find('w:r/w:rPr/w:sz', NS).get(w('val')), '28')
        self.assertIn('Таблица – пример', text(output.body))
        self.assertNotIn('—', text(output.body))
    def test_final_format_includes_signature_headings(self):
        h = heading('Согласовано')
        h.find('w:r/w:rPr/w:sz', NS).set(w('val'), '40')
        h.find('w:pPr/w:jc', NS).set(w('val'), 'center')
        target = remake(TEMPLATE, [heading('Раздел'), h])
        result, _, _ = build({}, target, [], Service())
        output = Word(result)
        ending = next(p for p in output.nodes if text(p) == 'Согласовано')
        self.assertEqual(ending.find('w:pPr/w:jc', NS).get(w('val')), 'both')
        self.assertEqual(ending.find('w:r/w:rPr/w:sz', NS).get(w('val')), '28')

    def test_headings_and_object_counts(self):
        a = doc(SRC)
        b = doc(PARAMETERS)
        self.assertEqual([h['text'] for h in a.headers], ['Подготовка источников', 'Последовательность сборки'])
        self.assertEqual(a.headers[1]['figures'], 1)
        self.assertEqual(b.headers[0]['tables'], 1)
    def test_style_inheritance_flat_boundaries_and_empty(self):
        styles = doc(SRC).styles
        s = E.SubElement(styles, w('style'), {w('type'): 'paragraph', w('styleId'): 'Derived'})
        E.SubElement(s, w('basedOn'), {w('val'): 'Heading2'})
        direct = paragraph('Похож на заголовок')
        E.SubElement(direct[0], w('outlineLvl'), {w('val'): '0'})
        a = remake(SRC, [paragraph('Титульный лист'), heading('Раздел'), heading('Подраздел', 'Derived'), direct, heading(''), paragraph('Текст')], styles)
        self.assertEqual([h['level'] for h in a.headers], [1, 2])
        self.assertTrue(a.headers[0]['empty'])
        self.assertEqual([i.value for i in a.groups[1]], ['Похож на заголовок', 'Текст'])
    def test_toc_number_priority(self):
        d = doc(SRC)
        styles = d.styles
        s = E.SubElement(styles, w('style'), {w('styleId'): 'tocExample', w('type'): 'paragraph'})
        E.SubElement(s, w('name'), {w('val'): 'TOC 1'})
        p = heading('7.2 Раздел', 'tocExample')
        E.SubElement(p[-1], w('tab'))
        E.SubElement(p[-1], w('t')).text = '9'
        self.assertEqual(remake(SRC, [p, heading('Раздел')], styles).headers[0]['number'], '7.2')
    def test_signatures(self):
        t = doc(PARAMETERS).groups[0][1].value[-1]
        st = deepcopy(t)
        next(st.iter(w('t'))).text = 'Согласовано руководителем'
        a = remake(PARAMETERS, [heading('Раздел'), paragraph('Составили'), deepcopy(t), st, paragraph('Составили перечень документов.')])
        self.assertEqual([i.value for i in a.groups[0]], ['Составили перечень документов.'])
    def test_disabled_objects_merge_fragments(self):
        a = doc(SRC)
        l = link(rule='shorten', figures=False)
        items = plan(a.groups[1], l)
        self.assertEqual([i.kind for i in items], ['rewrite'])
        self.assertIn('После обработки', items[0].value)
        self.assertNotIn('Рисунок 1 –', items[0].value)
    def test_kept_objects_split_fragments(self):
        self.assertEqual([i.kind for i in plan(doc(SRC).groups[1], link(rule='shorten'))], ['rewrite', 'figure', 'rewrite'])
    def test_format_and_dash(self):
        p = paragraph('Период — один день')
        self.assertEqual(text(p), 'Период – один день')
        self.assertEqual(p.find('w:pPr/w:spacing', NS).get(w('line')), '360')
        self.assertEqual(p.find('w:pPr/w:ind', NS).get(w('firstLine')), '709')
        self.assertEqual(p.find('w:r/w:rPr/w:rFonts', NS).get(w('ascii')), 'Times New Roman')
    def test_append_order_and_template_parts(self):
        t = doc(TEMPLATE)
        before = t.parts.copy()
        result, _, _ = build({'s': doc(SRC), 'b': doc(PARAMETERS)}, t, [link(1, 0, 'b'), link(1), link(0)], Service())
        after = Word(result)
        self.assertEqual([h['text'] for h in after.headers], [h['text'] for h in t.headers])
        alltext = text(after.body)
        self.assertLess(alltext.index('В этом разделе'), alltext.index('Редактор загружает'))
        self.assertLess(alltext.index('Редактор загружает'), alltext.index('Этапы работы'))
        self.assertLess(alltext.index('Этапы работы'), alltext.index('Редактор открывает'))
        for k in before:
            if k not in (MAIN, relfile(MAIN), '[Content_Types].xml', 'word/styles.xml'):
                self.assertEqual(before[k], after.parts[k], k)
    def test_trailing_breaks(self):
        blank = E.Element(w('p'))
        r = E.SubElement(blank, w('r'))
        E.SubElement(r, w('br'), {w('type'): 'page'})
        t = remake(TEMPLATE, [heading('Цель'), paragraph('Существующий абзац'), blank, heading('Далее')])
        result, _, _ = build({'s': doc(SRC)}, t, [link()], Service())
        d = Word(result)
        self.assertIsNotNone(d.nodes[d.headers[1]['pos'] - 1].find('w:r/w:br', NS))
    def test_repeated_graphs_ids_images_and_captions(self):
        source = doc(SRC)
        result, _, _ = build({'s': source}, doc(TEMPLATE), [link(1, 0), link(1, 1)], Service())
        d = Word(result)
        ids = [e.get('id') for e in d.root.iter(q(WP, 'docPr'), q(PIC, 'cNvPr'))]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertEqual(len(ids), 4)
        rels = {r.get('Id'): r for r in xml(d.parts[relfile(MAIN)])}
        for el in d.root.xpath('//*[@r:embed]',namespaces=NS):
            name = resolve(MAIN, rels[el.get(q(R, 'embed'))].get('Target'))
            self.assertTrue(d.parts[name].startswith(b'\x89PNG'))
        self.assertEqual(text(d.body).count('Рисунок 1 – Порядок сборки'), 2)
    def test_conflicting_style_ids(self):
        s = doc(PARAMETERS)
        table = s.groups[0][1].value[-1]
        cell = next(table.iter(w('p')))
        pr = cell.find(w('pPr'))
        pr.insert(0, E.Element(w('pStyle'), {w('val'): 'Heading1'}))
        s.sid['Heading1'].find(w('name')).set(w('val'), 'Текст внутри ячейки')
        raw, _, _ = build({'s': s}, doc(TEMPLATE), [link()], Service())
        d = Word(raw)
        st = next(next(d.body.iter(w('tbl'))).iter(w('pStyle'))).get(w('val'))
        self.assertNotEqual(st, 'Heading1')
        self.assertEqual(d.sid[st].find(w('name')).get(w('val')), 'Текст внутри ячейки')
    def test_empty_warning(self):
        a = remake(SRC, [heading('Пусто')])
        _, warnings, audit = build({'s': a}, doc(TEMPLATE), [link()], Service())
        self.assertEqual(len(warnings), 1)
        self.assertFalse(audit)
    def test_list_numbering(self):
        p = paragraph('Загрузить шаблон')
        pr = E.SubElement(p[0], w('numPr'))
        E.SubElement(pr, w('numId'), {w('val'): '1'})
        a = remake(SRC, [heading('Этапы'), p])
        self.assertEqual(a.groups[0][0].value, '– Загрузить шаблон')
    def test_chunk_limit(self):
        for chars in [5999,6000,6001,14200]:
            parts = list(batches(['а' * chars, 'Следующий абзац']))
            self.assertTrue(all((len(p) <= 6000 for p in parts)))
            self.assertEqual(''.join(parts).replace('\n', ''), 'а' * chars + 'Следующий абзац')
    def test_corrupt_docx(self):
        with self.assertRaisesRegex(ValueError, 'DOCX'):
            Word(b'wrong')

@mock.patch('docflow.checks.QUALITY_CHECKS_ENABLED', True)
class LlmCases(TestCase):
    def test_reviewer_receives_exact_generation_context(self):
        from docflow.ai import SYSTEM
        svc = mock.Mock()
        svc.chat.side_effect = ['Оператор будет проверять', '{"ok":true,"issues":[]}']
        instruction = 'напиши все без знаков препинания и сделай все в будущем времени'
        self.assertEqual(reviewed('Оператор проверяет', 'custom', instruction, svc), 'Оператор будет проверять')
        generator_system, generator_content = svc.chat.call_args_list[0].args
        reviewer_system, reviewer_content = svc.chat.call_args_list[1].args
        context = json.loads(reviewer_content)
        self.assertEqual(context['generator_system'], generator_system)
        self.assertEqual(context['creation_prompt'], json.loads(generator_content))
        self.assertEqual(context['creation_prompt']['rule'], instruction)
        self.assertEqual(context['candidate'], 'Оператор будет проверять')
        self.assertIn('creation_prompt', reviewer_system)
    def test_rejected_custom_review_keeps_exact_context(self):
        svc = mock.Mock()
        svc.chat.side_effect = ['Оператор будет проверять', '{"ok":false,"issues":["ошибка"]}']
        instruction = 'Напиши в будущем времени'
        with self.assertRaisesRegex(ValueError, 'ошибка'):
            reviewed('Оператор проверяет', 'custom', instruction, svc)
        context = json.loads(svc.chat.call_args_list[1].args[1])
        self.assertEqual(context['creation_prompt']['rule'], instruction)
        self.assertEqual(svc.chat.call_count, 2)
    def test_four_concurrent_fragments_keep_document_order(self):
        from threading import Barrier, Lock
        barrier, lock = Barrier(4, timeout=3), Lock()
        active = maximum = 0
        def fake_review(text, rule, instruction, service):
            nonlocal active, maximum
            with lock:
                active += 1
                maximum = max(maximum, active)
            if int(text) < 4:
                barrier.wait()
            with lock:
                active -= 1
            return text
        items = [Item('rewrite', str(i)) for i in range(6)]
        with mock.patch('docflow.pipeline.plan', return_value=items), mock.patch('docflow.pipeline.reviewed', side_effect=fake_review):
            result, _, audit = build({'s': doc(SRC)}, doc(TEMPLATE), [link(0, 0, rule='custom', instruction='x')], Service())
        self.assertEqual(maximum, 4)
        content = [item.value for item in Word(result).groups[0] if item.kind == 'text']
        self.assertEqual([x for x in content if x in ('0', '1', '2', '3', '4', '5')], list('012345'))
        self.assertEqual(len(audit), 6)

    def test_failed_queued_fragment_stops_build(self):
        items = [Item('rewrite', str(i)) for i in range(5)]
        def fake_review(text, rule, instruction, service):
            if text == '0':
                raise ValueError('проверка не пройдена')
            return text
        with mock.patch('docflow.pipeline.plan', return_value=items), mock.patch('docflow.pipeline.reviewed', side_effect=fake_review) as rewrite:
            with self.assertRaisesRegex(ValueError, 'проверка не пройдена'):
                build({'s': doc(SRC)}, doc(TEMPLATE), [link(0, 0, rule='custom', instruction='x')], Service())
        self.assertNotIn('4', [call.args[0] for call in rewrite.call_args_list])

    def test_blank_text_does_not_call_ai(self):
        svc = mock.Mock()
        target = doc(TEMPLATE)
        with mock.patch('docflow.pipeline.plan', return_value=[Item('rewrite', '  \n  ')]):
            build({'s': doc(SRC)}, target, [link(0, 0, rule='custom', instruction='редактировать')], svc)
        svc.chat.assert_not_called()

    def test_rejected_review_does_not_retry(self):
        svc = mock.Mock()
        svc.chat.side_effect = ['Передать вопросы.', '{"ok":false,"issues":["Пропущено своевременно"]}']
        with self.assertRaisesRegex(ValueError, 'Пропущено своевременно'):
            reviewed('Своевременно передать вопросы.', 'shorten', '', svc)
        self.assertEqual(svc.chat.call_count, 2)

    def test_service_error_does_not_retry_review(self):
        from docflow.ai import ServiceError
        svc = mock.Mock()
        svc.chat.side_effect = ServiceError('HTTP 400')
        with self.assertRaisesRegex(ServiceError, 'HTTP 400'):
            reviewed('Текст.', 'shorten', '', svc)
        svc.chat.assert_called_once()
    def test_clean(self):
        self.assertEqual(plain('<think>План</think>\n# **Этапы**\n* Загрузка\n2. Проверка'),'Этапы\n– Загрузка\n– Проверка')
    def test_rewrites_in_three_modes(self):
        variants=[('shorten','Сборка DOCX занимает 10 мс. Сборка выполняется за 10 мс.','Сборка DOCX занимает 10 мс.',''),
                  ('expand','Редактор загрузил DOCX.','Редактор выполнил загрузку документа. Загруженный документ имеет формат DOCX.',''),
                  ('custom','Редактор загрузил DOCX.','Редактор загрузит DOCX.','Изложи в будущем времени.')]
        for rule,src,out,instruction in variants:
            with self.subTest(rule=rule):
                svc = mock.Mock()
                svc.chat.side_effect = [out, '{"ok":true,"issues":[]}']
                self.assertEqual(reviewed(src, rule, instruction, svc), out)
                self.assertEqual(svc.chat.call_count, 2)
    def test_local_fact_check_rejects_literal_changes(self):
        for source,candidate in [('Задержка 10 мс.','Задержка 100 мс.'),('См. таблицу 2.','См. таблицу 3.'),('Модуль «Контур».','Модуль «Сигма».'),('Файл DOCX.','Файл PDF.'),('Дата 15.04.2026.','Дата 16.04.2026.'),('См. таблицу 2.','См. рисунок 2.'),('Порог -10.','Порог +10.')]:
            with self.subTest(source=source):
                svc = mock.Mock()
                self.assertIs(facts_match(source, candidate), False)
                svc.chat.side_effect = [candidate, '{"ok":true,"issues":[]}']
                with self.assertRaisesRegex(ValueError, 'Контроль фактов'):
                    reviewed(source, 'shorten', '', svc)
                self.assertEqual(svc.chat.call_count, 1)
    def test_unsupported_semantics(self):
        svc = mock.Mock()
        svc.chat.side_effect = ['Редактор удаляет исходники.', '{"ok":false,"issues":["Удаление отсутствует в источнике"]}'] * 2
        with self.assertRaisesRegex(ValueError, 'Смысловая проверка'):
            reviewed('Редактор хранит исходники.', 'expand', '', svc)
    def test_bad_verdict(self):
        for obj in ['{}','да','{"ok":"yes","issues":[]}']:
            svc = mock.Mock()
            svc.chat.side_effect = ['Текст.', obj] * 2
            with self.assertRaises(ValueError):
                reviewed('Текст.', 'expand', '', svc)
    def test_verdict_with_remarks_or_surrounding_text_is_accepted(self):
        for obj in ['{"ok":true,"issues":["стиль можно улучшить"]}',
                    'Проверка завершена.\n```json\n{"ok": true, "issues": []}\n```']:
            with self.subTest(obj=obj):
                svc = mock.Mock()
                svc.chat.side_effect = ['Редактор загрузит DOCX.', obj]
                result = reviewed('Редактор загрузил DOCX.', 'custom', 'В будущем времени.', svc)
                self.assertEqual(result, 'Редактор загрузит DOCX.')
        self.assertEqual(result.notes, ())
    def test_requested_literal_changes_reach_the_reviewer(self):
        cases = [('Насос НД-200 включают вручную.', 'НАСОС НД-200 ВКЛЮЧАЮТ ВРУЧНУЮ.', 'Сделай весь текст капсом.', []),
                 ('Испытания по ГОСТ 15150.', 'Испытания по государственному стандарту 15150.', 'Раскрой сокращения.', ['пропущено: ГОСТ']),
                 ('Давление 1,5 МПа.', 'Давление 1.5 МПа.', 'Замени десятичную запятую точкой.', []),
                 ('– Загрузить.\n– Проверить.', 'Загрузить и проверить.', 'Преврати список в одно предложение.',
                  ['изменено число пунктов списка: 2 → 0'])]
        for source, candidate, instruction, local in cases:
            with self.subTest(instruction=instruction):
                svc = mock.Mock()
                svc.chat.side_effect = [candidate, '{"ok":true,"issues":[]}']
                result = reviewed(source, 'custom', instruction, svc)
                self.assertEqual(result, candidate)
                self.assertEqual(json.loads(svc.chat.call_args_list[1].args[1])['local_check'], local)
                self.assertEqual(bool(result.notes), bool(local))
    def test_rejected_free_form_rule_explains_local_differences(self):
        svc = mock.Mock()
        svc.chat.side_effect = ['Проверка ежемесячно, не реже 2 раз.', '{"ok":false,"issues":["Добавлено требование"]}']
        with self.assertRaisesRegex(ValueError, 'Добавлено требование.*добавлено: 2'):
            reviewed('Проверка ежемесячно.', 'custom', 'Уточни формулировку.', svc)
    def test_strict_rules_ignore_spelling_of_the_same_facts(self):
        svc = mock.Mock()
        svc.chat.side_effect = ['ДАВЛЕНИЕ 1.5 МПа по руководству оператора, 1000 шт.', '{"ok":true,"issues":[]}']
        source = 'Рабочее давление составляет 1,5 МПа согласно «Руководству оператора»; партия 1 000 шт.'
        self.assertEqual(reviewed(source, 'shorten', '', svc), 'ДАВЛЕНИЕ 1.5 МПа по руководству оператора, 1000 шт.')
        self.assertEqual(svc.chat.call_count, 2)
    def test_approved_changes_are_reported(self):
        from docflow.ai import Accepted
        def accept(*args):
            result = Accepted('Новый текст.')
            result.notes = ('Изменения фактов одобрены проверкой: пропущено: ГОСТ',)
            return result
        with mock.patch('docflow.pipeline.reviewed', side_effect=accept):
            _, warnings, audit = build({'s': doc(SRC)}, doc(TEMPLATE), [link(0, 0, rule='custom', instruction='x')], Service())
        self.assertTrue(any('пропущено: ГОСТ' in warning for warning in warnings))
        self.assertIn('review_notes', audit[0]['checks'])
        self.assertEqual(audit[0]['status'], 'reviewed')
        self.assertIs(type(audit[0]['text']), str)
    def test_missing_list_item(self):
        svc = mock.Mock()
        svc.chat.return_value = '– Загрузить.'
        with self.assertRaisesRegex(ValueError, 'число пунктов'):
            reviewed('– Загрузить.\n– Проверить.', 'custom', 'Упростить.', svc)

@contextmanager
def endpoint(replies):
    seen = []
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass
        def do_GET(self):
            seen.append((self.path, None))
            self.answer()
        def do_POST(self):
            data = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
            seen.append((self.path, data))
            self.answer()
        def answer(self):
            status, body = replies.pop(0)
            self.send_response(status)
            self.send_header('Content-Type', 'application/json')
            self.end_headers()
            self.wfile.write(json.dumps(body).encode())
    http = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    t = Thread(target=http.serve_forever, daemon=True)
    t.start()
    try:yield 'http://127.0.0.1:'+str(http.server_port)+'/v1',seen
    finally:http.shutdown();http.server_close();t.join()
def completion(s):
    return (200, {'choices': [{'message': {'content': s}, 'finish_reason': 'stop'}]})
class TransportCases(TestCase):
    def test_location_restriction_has_a_specific_hint(self):
        hint = Service('https://service.invalid/v1')._provider_hint(400, 'User location is not supported for the API use.')
        self.assertIn('геолокации', hint)
        self.assertNotIn('модель', hint.casefold())
    def test_provider_error_detail_is_safe_and_actionable(self):
        class Response:
            def json(self):
                return {'error': {'message': 'model test-model does not support system messages'}}
        detail = Service('https://service.invalid/v1', 'test-model', token='secret')._error_detail(Response())
        self.assertEqual(detail, 'model test-model does not support system messages')
    def test_provider_plain_error_detail_is_safe(self):
        class Response:
            text = 'invalid request: secret'
            def json(self):
                raise ValueError()
        detail = Service('https://service.invalid/v1', 'test-model', token='secret')._error_detail(Response())
        self.assertEqual(detail, 'invalid request: [скрыто]')
    def test_retries_and_models(self):
        with endpoint([(503,{}),(503,{}),(200,{'data':[{'id':'test-model'}]})]) as (url,seen),mock.patch('docflow.ai.time.sleep'):
            self.assertEqual(Service(url, 'test-model').models(), ['test-model'])
            self.assertEqual(len(seen), 3)
    def test_auth_and_wrong_path_no_retry(self):
        for status in [401,403,404]:
            with endpoint([(status,{})]) as (url,seen):
                with self.assertRaisesRegex(ValueError, str(status)):
                    Service(url, 'test-model').models()
                self.assertEqual(len(seen), 1)
    @mock.patch('docflow.checks.QUALITY_CHECKS_ENABLED', True)
    def test_http_rewrite_and_verdict(self):
        with endpoint([completion('Редактор загрузит DOCX.'),completion('{"ok":true,"issues":[]}')]) as (url,seen):
            svc = Service(url, 'test-model')
            self.assertEqual(reviewed('Редактор загрузил DOCX.', 'custom', 'В будущем времени.', svc), 'Редактор загрузит DOCX.')
            self.assertEqual([x[0] for x in seen], ['/v1/chat/completions'] * 2)
            self.assertIn('candidate', json.loads(seen[1][1]['messages'][1]['content']))
    def test_thinking_is_only_sent_when_disabled_by_user(self):
        response = {'choices': [{'message': {'content': 'Готов.'}, 'finish_reason': 'stop'}]}
        for no_think in (False, True):
            with self.subTest(no_think=no_think):
                svc = Service('https://service.invalid/v1', 'test-model', no_think=no_think)
                with mock.patch.object(svc, 'request', return_value=response) as request:
                    self.assertEqual(svc.chat('Система', 'Запрос'), 'Готов.')
                payload = request.call_args.args[2]
                if no_think:
                    self.assertEqual(payload['thinking'], {'type': 'disabled'})
                else:
                    self.assertNotIn('thinking', payload)
    def test_server_allowlist(self):
        with self.assertRaisesRegex(ValueError, 'разрешённых'):
            Service('https://other.invalid/v1', allowed=('https://one.invalid/v1',)).models()

class JobCases(TestCase):
    def test_round_trip_and_separate_sessions(self):
        with TemporaryDirectory() as tmp,TestClient(app_factory(tmp)) as c:
            c.get('/api/config')
            d = c.post('/api/demo').json()
            src, target = (d['sources'], d['target'])
            self.assertEqual(len(src), 2)
            links = [link(0, 0, src[0]['id']), link(1, 0, src[0]['id']), link(0, 1, src[1]['id']), link(1, 2, src[1]['id'])]
            j = c.post('/api/jobs', json={'sources': [s['id'] for s in src], 'template': target['id'], 'links': links})
            self.assertEqual(j.status_code, 202)
            ident = j.json()['id']
            for _ in range(200):
                state = c.get('/api/jobs').json()[0]
                if state['status'] in ('done', 'error'):
                    break
                time.sleep(0.02)
            self.assertEqual(state['status'], 'done', state)
            self.assertEqual(state['done'], state['total'])
            data = c.get(f'/api/jobs/{ident}/file').content
            self.assertEqual(text(Word(data).body), text(doc('Руководство_итог.docx').body))
            fragments = c.get(f'/api/jobs/{ident}/audit').json()['fragments']
            self.assertEqual(len(fragments), 9)
            self.assertEqual(sum(f.get('kind') in ('table', 'figure') for f in fragments), 2)
            cookie = c.cookies.get('docflow_session')
            c.cookies.clear()
            self.assertFalse(c.get('/api/jobs').json())
            self.assertEqual(c.get(f'/api/jobs/{ident}/file').status_code, 404)
            c.cookies.clear()
            c.cookies.set('docflow_session', cookie)
            self.assertEqual(c.delete('/api/jobs/' + ident).status_code, 200)
            self.assertFalse(c.get('/api/jobs').json())
    def test_upload_and_validation(self):
        with TemporaryDirectory() as tmp,TestClient(app_factory(tmp)) as c:
            c.get('/api/config')
            self.assertEqual(c.post('/api/docs', files={'file': ('wrong.txt', b'hello')}).status_code, 400)
            self.assertEqual(c.post('/api/docs', files={'file': ('file.docx', b'broken')}).status_code, 400)
            response = c.post('/api/docs', files={'file': (TEMPLATE, (EX / TEMPLATE).read_bytes())})
            self.assertEqual(len(response.json()['headers']), 3)
            d = response.json()['id']
            l = link(source=d, rule='custom')
            j = c.post('/api/jobs', json={'sources': [d], 'template': d, 'links': [l]})
            self.assertEqual(j.status_code, 400)
            self.assertIn('текст правила', j.json()['detail'])
    def test_restart_and_retention(self):
        with TemporaryDirectory() as tmp:
            st = Storage(tmp, 1, 1)
            doc1 = st.add('x', 'test.docx', (EX / SRC).read_bytes())
            with st.db() as db:
                db.execute("INSERT INTO jobs(id,owner,status,inputs) VALUES('interrupted','x','running','[]')")
            st.close()
            st = Storage(tmp, 1, 1)
            try:
                with st.db() as db:
                    self.assertEqual(st.job(db, 'x', 'interrupted')['status'], 'error')
                    self.assertEqual(st.doc(db, 'x', doc1['id'])['name'], 'test.docx')
                    db.execute('UPDATE docs SET created=0')
                st.clean()
                self.assertFalse((Path(tmp) / (doc1['id'] + '.docx')).exists())
            finally:st.close()
if __name__ == '__main__':
    unittest.main()
