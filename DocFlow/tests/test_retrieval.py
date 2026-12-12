import tempfile
from unittest import TestCase, mock
from docflow.server import Storage
from test_pipeline import doc, SRC, remake, heading
from docflow.word import paragraph


class RetrievalTests(TestCase):
    def test_base_model_does_not_match_pro_variant(self):
        from docflow.retrieval import index,search,applies_to
        self.assertTrue(applies_to('М-120','М-120.'))
        self.assertTrue(applies_to('М-120 Pro','М-120  Pro'))
        with tempfile.TemporaryDirectory() as path:
            store=Storage(path,1,30)
            source=remake(SRC,[heading('М-120 Pro'),paragraph('Скорость 26 стр/мин')])
            try:
                with mock.patch.object(store,'queue_index'):
                    entry=store.add('alice','pro.docx',source.bytes())
                with mock.patch('docflow.retrieval.vectors',side_effect=RuntimeError('offline')):
                    index(store,entry['id'],source)
                    self.assertFalse(search(store,'alice',[entry['id']],'Скорость',subject='М-120')['results'])
                    self.assertTrue(search(store,'alice',[entry['id']],'Скорость',subject='М-120 Pro')['results'])
            finally: store.close()
    def test_product_in_file_name_does_not_hide_its_fragments(self):
        from docflow.retrieval import applies_to,document_label
        self.assertEqual(document_label('01_A_Паспорт_СК-240_ред1.docx'),'01 A Паспорт СК-240 ред1')
        passport=document_label('01_A_Паспорт_СК-240_ред1.docx')
        pro=document_label('03_C_Паспорт_СК-240_Pro_ред1.docx')
        self.assertTrue(applies_to('СК-240',' Технические характеристики Рабочее давление 10 МПа.',passport))
        self.assertTrue(applies_to('СК-240','Изделие СК-240 имеет давление 10 МПа.',passport))
        self.assertFalse(applies_to('СК-240',' Технические характеристики Рабочее давление 10 МПа.',pro))
        self.assertTrue(applies_to('СК-240 Pro',' Технические характеристики Рабочее давление 10 МПа.',pro))
        # The fragment's own product wins over the file's one.
        self.assertFalse(applies_to('СК-240','Для СК-240 Pro давление 12 МПа.',passport))
        # Unknown product: neither the fragment nor the document names one.
        self.assertFalse(applies_to('СК-240','Рабочее давление 10 МПа.','passport'))
        self.assertTrue(applies_to('насос','Рабочее давление','Паспорт насос'))

    def test_search_by_product_finds_fragments_of_a_named_file(self):
        from docflow.retrieval import index,search
        with tempfile.TemporaryDirectory() as path:
            store=Storage(path,1,30)
            base=remake(SRC,[heading('Характеристики'),paragraph('Скорость 20 стр/мин')])
            pro=remake(SRC,[heading('Характеристики'),paragraph('Скорость 26 стр/мин')])
            unnamed=remake(SRC,[heading('Изделие М-120'),paragraph('Назначение'),heading('Характеристики'),paragraph('Скорость 20 стр/мин')])
            try:
                with mock.patch.object(store,'queue_index'):
                    entries=[store.add('alice',name,d.bytes()) for name,d in
                             (('Паспорт_М-120_ред1.docx',base),('Паспорт_М-120_Pro_ред1.docx',pro),('passport.docx',unnamed))]
                with mock.patch('docflow.retrieval.vectors',side_effect=RuntimeError('offline')):
                    for entry,d in zip(entries,(base,pro,unnamed)):
                        index(store,entry['id'],d)
                    ids=[e['id'] for e in entries]
                    found=lambda subject:{r['doc_id'] for r in search(store,'alice',ids,'Скорость',subject=subject)['results']}
                    self.assertEqual(found('М-120'),{ids[0],ids[2]})
                    self.assertEqual(found('М-120 Pro'),{ids[1]})
            finally: store.close()

    def test_persistent_quotes_and_owner_filter(self):
        from docflow.retrieval import index, search
        with tempfile.TemporaryDirectory() as path:
            store=Storage(path,1,30)
            try:
                with mock.patch.object(store,'queue_index'):
                    source=store.add('alice','source.docx',doc(SRC).bytes())
                with mock.patch('docflow.retrieval.vectors',side_effect=RuntimeError('offline')):
                    index(store,source['id'],doc(SRC))
                    text=doc(SRC).groups[0][0].value
                    result=search(store,'alice',[source['id']],text)
                    self.assertTrue(result['results'])
                    self.assertEqual(result['mode'],'lexical')
                    from docflow.word import text as node_text
                    for address in result['results'][0]['addresses']:
                        original=node_text(doc(SRC).body[address['item']])
                        self.assertEqual(original[address['start']:address['end']],address['quote'])
                    with self.assertRaises(Exception):
                        search(store,'bob',[source['id']],text)
                self.assertTrue((store.root/'catalog.sqlite3').exists())
                with store.db() as db:
                    db.execute('UPDATE docs SET created=0 WHERE id=?',(source['id'],))
                store.clean()
                with store.db() as db:
                    self.assertEqual(db.execute('SELECT COUNT(*) FROM evidence').fetchone()[0],0)
                    self.assertEqual(db.execute('SELECT COUNT(*) FROM evidence_fts').fetchone()[0],0)
            finally:
                store.close()


class ChunkingTests(TestCase):
    """Search quotes must be readable evidence: whole table rows, no bare headings, whole words."""
    def table(self, rows):
        from lxml import etree as E
        from docflow.word import w
        node = E.Element(w('tbl'))
        for values in rows:
            row = E.SubElement(node, w('tr'))
            for value in values:
                E.SubElement(row, w('tc')).append(paragraph(value))
        return node

    def test_table_rows_are_quotes_and_cells_keep_their_addresses(self):
        from docflow.retrieval import windows
        from docflow.orchestration_runs import select_evidence
        from docflow.word import text
        source = remake(SRC, [heading('Характеристики'), self.table([
            ('Параметр', 'Значение', 'Единица'), ('Рабочая температура', 'от −10 до +35', '°C'), ('Масса', '', 'кг')])])
        with mock.patch('docflow.embeddings.tokenizer', side_effect=ImportError):
            chunks = list(windows(source, 'Паспорт.docx'))
        self.assertEqual([c['quote'] for c in chunks], ['Рабочая температура | от −10 до +35 | °C', 'Масса | кг'])
        self.assertIn('Параметр | Значение | Единица', chunks[0]['context'])
        hits = [dict(c, id=str(i), doc_id='s', revision='r') for i, c in enumerate(chunks)]
        cells = select_evidence({'s': source}, hits)
        self.assertEqual([(e['row'], e['column'], e['quote']) for e in cells],
                         [(1, 0, 'Рабочая температура'), (1, 1, 'от −10 до +35'), (1, 2, '°C'), (2, 0, 'Масса'), (2, 2, 'кг')])
        table = source.body[1]
        for e in cells:
            self.assertEqual(text(table.findall(w_('tr'))[e['row']].findall(w_('tc'))[e['column']]), e['quote'])

    def test_one_row_and_one_column_tables_are_not_lost(self):
        from docflow.retrieval import windows
        source = remake(SRC, [self.table([('Код', 'E17')]), self.table([('Первая строка',), ('Вторая строка',)])])
        with mock.patch('docflow.embeddings.tokenizer', side_effect=ImportError):
            quotes = [c['quote'] for c in windows(source)]
        self.assertEqual(quotes, ['Код | E17', 'Первая строка', 'Вторая строка'])

    def test_headings_are_context_not_quotes(self):
        from docflow.retrieval import windows
        source = remake(SRC, [heading('Обслуживание'), paragraph('Фильтр промывайте раз в месяц.')])
        with mock.patch('docflow.embeddings.tokenizer', side_effect=ImportError):
            chunks = list(windows(source, 'Паспорт.docx'))
        self.assertEqual([c['quote'] for c in chunks], ['Фильтр промывайте раз в месяц.'])
        self.assertIn('Обслуживание', chunks[0]['context'])

    def test_windows_without_tokenizer_never_cut_words(self):
        from docflow.retrieval import windows
        words = [f'слово{i}' for i in range(1500)]
        source = remake(SRC, [paragraph(' '.join(words))])
        with mock.patch('docflow.embeddings.tokenizer', side_effect=ImportError):
            chunks = list(windows(source))
        self.assertGreater(len(chunks), 1)
        for chunk in chunks:
            self.assertRegex(chunk['quote'], r'^слово\d+')
            self.assertRegex(chunk['quote'], r'слово\d+$')
            self.assertTrue(set(chunk['quote'].split()) <= set(words))


def w_(tag):
    from docflow.word import w
    return w(tag)



class SubjectIsNotASearchWordTests(TestCase):
    def test_lexical_search_does_not_match_on_subject_alone(self):
        from docflow.retrieval import index,search
        with tempfile.TemporaryDirectory() as path:
            store=Storage(path,1,30)
            source=remake(SRC,[heading('Назначение'),paragraph('Паспорт компрессора КП-30 для шиномонтажа.'),
                               heading('Масло'),paragraph('Масло меняют каждые 400 ч.')])
            try:
                with mock.patch.object(store,'queue_index'):
                    entry=store.add('alice','КП-30.docx',source.bytes())
                with mock.patch('docflow.retrieval.vectors',side_effect=RuntimeError('offline')):
                    index(store,entry['id'],source)
                    quotes=[r['quote'] for r in search(store,'alice',[entry['id']],'КП-30 масло',subject='КП-30')['results']]
                    self.assertTrue(quotes)
                    self.assertFalse(any('шиномонтаж' in q for q in quotes),quotes)
            finally: store.close()
