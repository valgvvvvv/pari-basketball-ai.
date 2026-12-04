import unittest

import learning_pipeline


class AgentAccuracyPipelineTests(unittest.TestCase):
    def test_agent_accuracy_uses_one_latest_observation_per_completed_game_period(self):
        observations = {}
        labels = {}
        for i in range(12):
            event_id = f'game-{i:02d}'
            identity = f'obs-{i:02d}'
            agents = [
                {'id': 'supporter', 'name': 'Supporter', 'revised_opinion': 'support'},
                {'id': 'challenger', 'name': 'Challenger', 'revised_opinion': 'challenge'},
                {'id': 'abstainer', 'name': 'Abstainer', 'revised_opinion': 'abstain'},
                {'id': 'coordinator', 'name': 'Coordinator', 'revised_opinion': 'coordinator'},
            ]
            observations[identity] = {
                'event_id': event_id, 'target': 'period', 'period': 2,
                'captured_at': f'2026-01-{i+1:02d}T10:00:00Z',
                'prediction': {'interval80': [40, 60], 'agent_council': {'agents': agents}},
            }
            labels[identity] = {
                'target': 'period', 'game_id': event_id, 'period': 2,
                'actual': 50 if i % 2 == 0 else 70,
            }

        # An earlier snapshot for the same game-period must not double-count the game.
        observations['obs-00-old'] = {
            'event_id': 'game-00', 'target': 'period', 'period': 2,
            'captured_at': '2026-01-01T09:00:00Z',
            'prediction': {'interval80': [40, 60], 'agent_council': {'agents': [
                {'id': 'supporter', 'name': 'Supporter', 'revised_opinion': 'challenge'},
            ]}},
        }
        labels['obs-00-old'] = {'target': 'period', 'game_id': 'game-00', 'period': 2, 'actual': 50}

        report = learning_pipeline.agent_accuracy_report(observations, labels)
        self.assertEqual(report['status'], 'available')
        self.assertEqual(report['evaluated_game_periods'], 12)
        by_id = {row['id']: row for row in report['per_agent']}
        self.assertEqual(by_id['supporter']['support'], 12)
        self.assertEqual(by_id['supporter']['support_hit'], 6)
        self.assertEqual(by_id['supporter']['support_interval_coverage'], 0.5)
        self.assertEqual(by_id['challenger']['challenge'], 12)
        self.assertEqual(by_id['challenger']['challenge_miss'], 6)
        self.assertEqual(by_id['challenger']['challenge_interval_miss_rate'], 0.5)
        self.assertEqual(by_id['abstainer']['abstain'], 12)
        self.assertNotIn('coordinator', by_id)
        self.assertFalse(report['production_eligible'])

    def test_insufficient_completed_periods_are_not_claimed_as_accuracy(self):
        report = learning_pipeline.agent_accuracy_report({}, {})
        self.assertEqual(report['status'], 'insufficient_sample')
        self.assertEqual(report['evaluated_game_periods'], 0)
        self.assertFalse(report['production_eligible'])


if __name__ == '__main__':
    unittest.main()
