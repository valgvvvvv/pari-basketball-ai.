import unittest

import learning_service
from unittest.mock import patch


class PreparedSnapshotTests(unittest.TestCase):
    def test_numeric_preparation_is_reused_and_failure_does_not_stop_baseline(self):
        data={'checked_at_utc':'2026-12-08T10:00:00Z','events':[{'id':'one'}]}
        with patch.object(learning_service,'predict',side_effect=[OSError('unavailable'),{'status':'shadow','center':40}]) as predict,\
             patch.object(learning_service.agent_council,'evaluate',return_value={}):
            learning_service.prepare_predictions(data,{})
            self.assertEqual(data['events'][0]['learning']['match']['status'],'waiting')
            learning_service.attach(data,{},False)
            self.assertEqual(predict.call_count,2)
            self.assertEqual(data['events'][0]['learning']['period']['center'],40)


class FormatFallbackTests(unittest.TestCase):
    def test_bad_format_model_uses_only_quality_checked_general_shadow(self):
        from unittest.mock import patch
        good = {'report': {'games': 60, 'mae': 4.3, 'bias': .2},
                'train_games': 100, 'calibration_games': 30, 'trained_through': '2025-01-01T00:00:00Z',
                'evidence': ['test'], 'calibration_errors': [-5, 0, 5]}
        bad = {**good, 'report': {'games': 60, 'mae': 4.4, 'bias': -3.4}}
        artifact = {'version': 'test', 'models': {'universal_4x10:period:universal': bad,
                                               'universal:period:universal': good}}
        state = {'remaining': 300, 'current': 20, 'period_current': 20,
                 'period_elapsed': 300, 'statistics': {}}
        event = {'period': 2, 'period_count': 4, 'period_length_seconds': 600}
        with patch.object(learning_service, 'artifact', return_value=artifact), \
             patch.object(learning_service, 'state_from_event', return_value=('unknown', state)), \
             patch.object(learning_service.model, 'center', return_value=40), \
             patch.object(learning_service.model, 'interval', return_value=[30,50]), \
             patch.object(learning_service.model, 'residuals', return_value=[-5,0,5]):
            result = learning_service.predict(event, 'period', '2026-12-07T00:00:00Z')
        self.assertEqual(result['status'], 'shadow')
        self.assertEqual(result['report'], good['report'])
        self.assertIn('format_model_rejection', result)
        self.assertFalse(result['priority'])


class AgentCouncilPersistenceTests(unittest.TestCase):
    def test_shadow_council_is_kept_with_the_frozen_learning_observation(self):
        import json
        import os
        import tempfile
        from datetime import datetime, timezone
        from pathlib import Path
        from unittest.mock import patch

        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {
            'LEARNING_STATE_PATH': str(Path(folder) / 'learning.sqlite3')
        }):
            checked = datetime.now(timezone.utc).isoformat()
            event = {
                'id': 'council-history-event', 'sport_id': 'unknown',
                'team1': 'A', 'team2': 'B', 'start_time': checked,
                'period': 2, 'period_count': 4, 'period_length_seconds': 600,
                'raw': {'team1Id': '1', 'team2Id': '2'},
                'period_scores': [[20, 18]],
            }
            prediction = {
                'status': 'shadow', 'target': 'period', 'calibrated': False,
                'priority': False, 'model_version': 'test-v1', 'center': 90.0,
                'expected_remaining': 20.0, 'interval80': [80.0, 100.0],
                'profile': 'core', 'cohort': 'universal', 'model_scope': 'universal_transfer',
                'state': {'period_elapsed': 300},
            }
            council = {'decision': 'mixed_opinions', 'agent_count': 20,
                       'telegram_impact': False, 'fingerprint': 'test-fingerprint'}
            learning_service.observe(event, checked, {'period': prediction}, {'period': council})
            rows = learning_service.export()
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]['prediction']['agent_council'], council)


class AgentAccuracyTests(unittest.TestCase):
    def test_agent_accuracy_uses_completed_period_scores_and_latest_frozen_opinions(self):
        import json
        import os
        import tempfile
        from datetime import datetime, timezone
        from pathlib import Path
        from unittest.mock import patch

        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {
            'LEARNING_STATE_PATH': str(Path(folder) / 'learning.sqlite3')
        }):
            learning_service._AGENT_ACCURACY_CACHE.update(at=0.0, value=None)
            checked = datetime.now(timezone.utc).isoformat()
            event = {
                'id': 'agent-accuracy-event', 'sport_id': 'unknown',
                'team1': 'A', 'team2': 'B', 'start_time': checked,
                'period': 3, 'period_count': 4, 'period_length_seconds': 600,
                'raw': {'team1Id': '1', 'team2Id': '2'},
                'period_scores': [[20, 18], [22, 20]],
            }
            prediction = {
                'status': 'shadow', 'target': 'period', 'calibrated': False,
                'priority': False, 'model_version': 'test-v1', 'center': 50.0,
                'expected_remaining': 10.0, 'interval80': [45.0, 55.0],
                'profile': 'core', 'cohort': 'universal', 'model_scope': 'universal_transfer',
                'state': {'period_elapsed': 300},
            }
            council = {'agents': [
                {'id': 'supporter', 'name': 'Supporter', 'revised_opinion': 'support'},
                {'id': 'challenger', 'name': 'Challenger', 'revised_opinion': 'challenge'},
                {'id': 'abstainer', 'name': 'Abstainer', 'revised_opinion': 'abstain'},
                {'id': 'coordinator', 'name': 'Coordinator', 'revised_opinion': 'coordinator'},
            ]}
            learning_service.observe(event, checked, {'period': prediction}, {'period': council})
            db = learning_service.database()
            try:
                db.execute('INSERT OR REPLACE INTO primary_evidence VALUES (?,?,?)',
                           ('agent-accuracy-event', 3, json.dumps({'score': [25, 24], 'source': 'PARI completed period'})))
                db.commit()
            finally:
                db.close()

            report = learning_service.agent_accuracy()
            self.assertEqual(report['evaluated_game_periods'], 1)
            by_id = {row['id']: row for row in report['per_agent']}
            self.assertEqual(by_id['supporter']['support_hit'], 1)
            self.assertEqual(by_id['supporter']['diagnostic_accuracy'], 1.0)
            self.assertEqual(by_id['challenger']['challenge_miss'], 0)
            self.assertEqual(by_id['challenger']['diagnostic_accuracy'], 0.0)
            self.assertEqual(by_id['abstainer']['abstain'], 1)
            self.assertNotIn('coordinator', by_id)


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
