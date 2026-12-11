import unittest

from docflow.office_tokens import issue, verify


class OfficeTokenTests(unittest.TestCase):
    def test_token_binds_document_owner_operation_and_expiry(self):
        token = issue(b'secret', 'doc', 'owner', 'download', expires=200)
        self.assertEqual(verify(b'secret', token, 'download', now=199), ('doc', 'owner'))
        self.assertIsNone(verify(b'secret', token, 'callback', now=199))
        self.assertIsNone(verify(b'secret', token, 'download', now=200))
        self.assertIsNone(verify(b'other', token, 'download', now=199))
        self.assertIsNone(verify(b'secret', token + 'x', 'download', now=199))

    def test_malformed_tokens_rejected(self):
        for token in ('', 'invalid', 'a.b', 'a' * 10000):
            self.assertIsNone(verify(b'secret', token, 'download', now=1))
