import unittest
import agent_council


class DisjointTempoTests(unittest.TestCase):
    def opinion(self, state):
        rows = agent_council._evaluate_specialists({}, 'period', {'state': state}, 0)
        return next(r for r in rows if r['id'] == 'period_pace')

    def test_first_minute_burst_cannot_confirm_itself(self):
        opinion = self.opinion({'overall_current': 20, 'elapsed': 60,
                                'period_current': 20, 'period_elapsed': 60})
        self.assertEqual(opinion['initial_opinion'], 'abstain')

    def test_slow_first_minute_cannot_confirm_itself(self):
        opinion = self.opinion({'overall_current': 1, 'elapsed': 60,
                                'period_current': 1, 'period_elapsed': 60})
        self.assertEqual(opinion['initial_opinion'], 'abstain')

    def test_burst_is_compared_to_completed_period_only(self):
        opinion = self.opinion({'overall_current': 60, 'elapsed': 660,
                                'period_current': 20, 'period_elapsed': 60})
        self.assertEqual(opinion['initial_opinion'], 'challenge')
        self.assertEqual(opinion['evidence']['completed_period_rate'], 4)
