import tempfile
from unittest import TestCase, mock
from docflow.server import Storage
from test_pipeline import doc, SRC, remake, heading
from docflow.word import paragraph


@mock.patch('docflow.checks.QUALITY_CHECKS_ENABLED', True)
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
