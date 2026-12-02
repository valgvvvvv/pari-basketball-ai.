from pathlib import Path
import re
import unittest
from unittest.mock import patch

import server


class BuildVersionTests(unittest.TestCase):
    def test_api_release_matches_every_frontend_script_cache(self):
        version=server.build_version()
        html=(Path(__file__).resolve().parents[1]/'static'/'index.html').read_text(encoding='utf-8')
        caches=re.findall(r'<script src="/static/[^?]+\?v=([^"]+)"',html)
        self.assertEqual(len(caches),3)
        self.assertEqual(set(caches),{version['release']})
        self.assertIn('id="buildVersion"',html)

    def test_only_a_commit_hash_is_exposed(self):
        with patch.dict(server.os.environ,{'RENDER_GIT_COMMIT':'a'*40}):
            self.assertEqual(server.build_version()['commit'],'a'*40)
        with patch.dict(server.os.environ,{'RENDER_GIT_COMMIT':'not-a-commit-secret'}):
            self.assertIsNone(server.build_version()['commit'])
