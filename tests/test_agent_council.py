import copy
import unittest
from datetime import datetime, timezone

import agent_council


class AgentCouncilTests(unittest.TestCase):
    def setUp(self):
        agent_council._HISTORY.clear()\n        agent_council._COUNTS.clear()
        self.now = datetime.now(timezone.utc)
        self.event = {
            "id": "council-test",
            "period": 3,
            "period_count": 4,
            "period_length_seconds": 600,
            "score": [70, 65],
            "period_scores": [[20, 18], [22, 20]],
            "clock": "05:00",
            "timer_semantics_verified": True,
            "feed_checked_at_utc": self.now.isoformat(),
            "clock_integrity": {"valid": True},
            "verified_total_markets": [{"target": "quarter", "period": 3, "line": 90.5}],
            "team_history": {"teams": [
                {"summary": {"sample_size": 5}},
                {"summary": {"sample_size": 4}},
            ]},
        }
        self.prediction = {
            "status": "shadow",
            "target": "period",
            "quality_gate": "passed",
            "train_games": 80,
            "center": 90.0,
            "baseline_center": 89.0,
            "expected_remaining": 20.0,
            "interval80": [80.0, 100.0],
            "model_version": "test-v1",
            "report": {"games": 20, "mae": 5.0},
            "state": {
                "current": 45,
                "overall_current": 135,
                "elapsed": 1800,
                "remaining": 300,
                "period_elapsed": 300,
                "period_current": 42,
                "recent_rate": 4.5,
                "statistics": {
                    "field_goals_attempted": 45,
                    "free_throws_attempted": 12,
                    "offensive_rebounds": 8,
                    "turnovers": 6,
                    "team_fouls": 10,
                },
            },
        }

    def evaluate(self, event=None, prediction=None, now=None):
        return agent_council.evaluate(event or self.event, "period",
                                      prediction or self.prediction,
                                      now=now or self.now.timestamp())

    def test_exactly_19_specialists_plus_one_coordinator_and_four_rounds(self):
        result = self.evaluate()
        self.assertEqual(result["agent_count"], 20)
        self.assertEqual(result["specialist_count"], 19)
        self.assertEqual(len(result["agents"]), 20)
        self.assertEqual(result["agents"][-1]["id"], "coordinator")
        self.assertEqual([r["number"] for r in result["rounds"]], [1, 2, 3, 4])
        self.assertEqual(len(result["rounds"][0]["items"]), 19)
        self.assertEqual(len(result["rounds"][2]["items"]), 19)
        self.assertIn(result["decision"], {"supports_shadow", "challenges_shadow", "mixed_opinions", "insufficient_evidence"})
        self.assertEqual(result["data_quality"]["status"], "adequate_for_shadow_review")
        self.assertFalse(result["admission_status"]["production_eligible"])

    def test_missing_inputs_abstain_instead_of_becoming_zero(self):
        prediction = copy.deepcopy(self.prediction)
        prediction["state"]["statistics"] = {}
        result = self.evaluate(prediction=prediction)
        by_id = {a["id"]: a for a in result["agents"]}
        for key in ("field_goal_volume", "free_throw_volume", "offensive_rebounds", "turnovers", "team_fouls"):
            self.assertEqual(by_id[key]["revised_opinion"], "abstain")
        self.assertEqual(result["data_quality"]["status"], "limited")

    def test_debate_can_weaken_support_after_independent_high_severity_challenges(self):
        event = copy.deepcopy(self.event)
        event.update(score_conflict=True, timer_semantics_verified=False,
                     period_score_conflicts=["mismatch"])
        event["feed_checked_at_utc"] = "2000-01-01T00:00:00Z"
        prediction = copy.deepcopy(self.prediction)
        prediction.update(quality_gate="blocked", train_games=10)
        result = self.evaluate(event=event, prediction=prediction)
        round1 = {x["agent_id"]: x["opinion"] for x in result["rounds"][0]["items"]}
        round3 = {x["agent_id"]: x["revised"] for x in result["rounds"][2]["items"]}
        self.assertTrue(any(round1[k] == "support" and round3[k] == "abstain" for k in round1))

    def test_history_only_adds_when_inputs_change(self):
        first = self.evaluate()
        same = self.evaluate()
        self.assertEqual(first["recalculation_count"], 1)
        self.assertEqual(same["recalculation_count"], 1)
        event = copy.deepcopy(self.event)
        event["score"] = [71, 65]
        changed = self.evaluate(event=event)
        self.assertEqual(changed["recalculation_count"], 2)
        self.assertIn("счёт", changed["recalculation_reason"])

    def test_shadow_council_never_mutates_prediction_or_production_controls(self):
        before = copy.deepcopy(self.prediction)
        result = self.evaluate()
        self.assertEqual(self.prediction, before)
        self.assertFalse(result["production_eligible"])
        self.assertFalse(result["automatic_priority_enabled"])
        self.assertFalse(result["telegram_impact"])
        self.assertFalse(result["forecast_mutation"])

    def test_no_base_prediction_means_no_vote(self):
        result = self.evaluate(prediction={"status": "waiting", "target": "period"})
        self.assertEqual(result["decision"], "no_base_forecast")
        self.assertEqual(result["votes"]["abstain"], 19)


if __name__ == "__main__":
    unittest.main()
