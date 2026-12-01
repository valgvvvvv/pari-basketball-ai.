import unittest

import learning_service


class ModelAssetUrlTests(unittest.TestCase):
    def test_release_asset_url_accepts_only_repository_asset_api_urls(self):
        asset = {'url':'https://api.github.com/repos/valgvvvvv/pari-basketball-ai./releases/assets/12345'}
        self.assertEqual(learning_service.release_asset_url(asset), asset['url'])
        with self.assertRaises(ValueError):
            learning_service.release_asset_url({'url':'https://example.com/model.json'})

    def test_fresh_asset_url_adds_cache_buster_to_signed_redirect_source(self):
        asset = {'url':'https://api.github.com/repos/valgvvvvv/pari-basketball-ai./releases/assets/12345'}
        self.assertEqual(learning_service.fresh_release_asset_url(asset, nonce=987),
                         asset['url'] + '?cache_bust=987')


if __name__ == '__main__':
    unittest.main()
