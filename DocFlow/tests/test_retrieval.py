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
