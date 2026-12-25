"""A new installation has no catalog and no marketplace keys; pages must still open."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import ozon
import server


class FirstStartTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.data = Path(folder.name)
        patcher = patch.object(server, 'DATA', self.data)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_missing_catalog_is_empty(self):
        self.assertEqual(server.raw_catalog(), {'products': [], 'shops': []})

    def test_saved_catalog_is_returned_unchanged(self):
        saved = {'products': [{'key': '1:2'}], 'shops': [{'id': 1}], 'importedAt': 'x'}
        (self.data / 'catalog.json').write_text(json.dumps(saved))
        self.assertEqual(server.raw_catalog(), saved)

    def test_damaged_catalog_is_still_an_error(self):
        (self.data / 'catalog.json').write_text('{')
        with self.assertRaises(ValueError):
            server.raw_catalog()

    def test_missing_ozon_keys_never_reach_the_network(self):
        for cfg in ({}, {'OZON_CLIENT_ID': '', 'OZON_API_KEY': ''}, {'OZON_CLIENT_ID': '1'}):
            with patch.object(ozon, 'config', return_value=cfg), patch.object(ozon, 'request') as request:
                with self.assertRaises(RuntimeError):
                    ozon.call('/v1/x', {})
                request.assert_not_called()


if __name__ == '__main__':
    unittest.main()
