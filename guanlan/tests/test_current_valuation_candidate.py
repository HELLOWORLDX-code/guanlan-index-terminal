import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tools.build_current_valuation_candidate import compose


class CurrentValuationCandidateTests(unittest.TestCase):
    def test_composes_controlled_and_candidate_metrics_without_publishing(self):
        constituent = {"tradeDate": "20260831", "candidateMetrics": {"pb": 1.5, "pe_ttm": 12,
            "ps_ttm": 2.0, "dividend_yield_ttm": 3.0},
            "marketValueCoveragePercent": {"ps_ttm": 100, "dividend_yield_ttm": 96},
            "officialControls": {"pb": {"relativeErrorPercent": .2}}}
        loss = {"tradeDate": "20260831", "candidatePeTtm": 15.0,
                "relativeErrorPercent": .3, "controlState": "passed"}
        fundamental = {"tradeDate": "20260831", "controlState": "review_required",
                       "candidateMetrics": {}, "marketValueCoveragePercent": {}}
        result = compose(constituent, loss, fundamental)
        self.assertAlmostEqual(result["metrics"]["roe_ttm_derived"]["value"], 10)
        self.assertAlmostEqual(result["metrics"]["earnings_yield_ttm"]["value"], 100 / 15)
        self.assertEqual(result["metrics"]["ps_ttm"]["state"], "candidate_reference_missing")
        self.assertFalse(result["desktopPublish"])

    def test_rejects_uncontrolled_pe_or_pb(self):
        base = {"tradeDate": "20260831", "candidateMetrics": {"pb": 1, "pe_ttm": 1, "ps_ttm": 1,
                "dividend_yield_ttm": 1}, "marketValueCoveragePercent": {"ps_ttm": 100,
                "dividend_yield_ttm": 100}, "officialControls": {"pb": {"relativeErrorPercent": 2}}}
        with self.assertRaisesRegex(ValueError, "pb_control"):
            compose(base, {"tradeDate": "20260831", "controlState": "passed", "candidatePeTtm": 1,
                           "relativeErrorPercent": 0}, {"tradeDate": "20260831"})


if __name__ == "__main__": unittest.main()
