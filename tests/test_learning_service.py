import unittest

import learning_service


class ModelAssetUrlTests(unittest.TestCase):
    def test_release_asset_url_accepts_only_repository_asset_api_urls(self):
        asset = {'url':'https://api.github.com/repos/valgvvvvv/pari-basketball-ai./releases/assets/12345'}
        self.assertEqual(learning_service.release_asset_url(asset), asset['url'])
        with self.assertRaises(ValueError):
            learning_service.release_asset_url({'url':'https://example.com/model.json'})

    def test_learning_database_recreates_schema_after_ephemeral_file_removal(self):
        import os
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {'LEARNING_STATE_PATH':str(Path(folder)/'learning.sqlite3')}):
            first=learning_service.database()
            first.close()
            Path(os.environ['LEARNING_STATE_PATH']).unlink()
            second=learning_service.database()
            try:
                names={r[0] for r in second.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                self.assertTrue({'observations','primary_evidence'}.issubset(names))
            finally:
                second.close()

    def test_fresh_asset_url_adds_cache_buster_to_signed_redirect_source(self):
        asset = {'url':'https://api.github.com/repos/valgvvvvv/pari-basketball-ai./releases/assets/12345'}
        self.assertEqual(learning_service.fresh_release_asset_url(asset, nonce=987),
                         asset['url'] + '?cache_bust=987')


if __name__ == '__main__':
    unittest.main()
