import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from tools.audit_daily_composite_metric_candidate import audit, compare, metric_evidence, summarize


def item(day, pe=10.0, pb=2.0):
    return {
        "tradeDate": day,
        "membershipCarryForwardDays": 1,
        "metrics": {
            "pe_ttm": {"value": pe, "coveragePercent": 99.5},
            "pe_ttm_loss_adjusted": {"value": pe, "coveragePercent": 100.0},
            "pb": {"value": pb, "coveragePercent": 99.7},
            "ps_ttm": {"value": 1.5, "coveragePercent": 99.8},
            "dividend_yield_ttm": {"value": 2.1, "coveragePercent": 95.0},
        },
    }


class DailyCandidateAuditTests(unittest.TestCase):
    def test_summary_reports_daily_coverage(self):
        result = summarize([item("20260827"), item("20260828")])
        self.assertEqual(result["weekendObservationCount"], 0)
        self.assertEqual(result["metrics"]["ps_ttm"]["availableDateCount"], 2)

    def test_duplicate_dates_fail_closed(self):
        with self.assertRaisesRegex(ValueError, "dates_not_unique"):
            summarize([item("20260828"), item("20260828")])

    def test_compare_uses_exact_dates(self):
        result = compare([item("20260828")], {
            ("20260828", "PE_TTM"): 10.1, ("20260828", "PE"): 10.0,
            ("20260828", "PB"): 2.0})
        self.assertEqual(result["pe_ttm"]["overlapDateCount"], 1)
        self.assertEqual(result["pe_ttm_loss_adjusted_vs_source_pe"]["withinOnePercentCount"], 1)
        self.assertAlmostEqual(result["pb"]["medianRelativeErrorPercent"], 0.0)

    def test_candidate_remains_disabled(self):
        candidate = {
            "schema": "guanlan.daily-composite-metric-candidate.v2",
            "indexCode": "000300.CSI", "formalValuation": "disabled",
            "providerIndexCode": "000300.SH",
            "desktopPublish": False, "frequency": "daily", "items": [item("20260828")],
        }
        self.assertEqual(audit(candidate, {})["formalValuation"], "disabled")

    def test_metric_gates_do_not_promote_uncontrolled_ps_or_dividend(self):
        coverage = summarize([item("20260827"), item("20260828")])
        controls = compare([item("20260828")], {
            ("20260828", "PE_TTM"): 10.0, ("20260828", "PB"): 2.0})
        gates = metric_evidence(coverage, controls)
        self.assertEqual(gates["pe_ttm"]["independentControlOverlapDateCount"], 1)
        self.assertEqual(gates["pb"]["independentControlOverlapDateCount"], 1)
        self.assertEqual(gates["ps_ttm"]["independentControlOverlapDateCount"], 0)
        self.assertIn("independent_same_date_index_control", gates["dividend_yield"]["missingGates"])
        self.assertTrue(all(not gate["publishEligible"] for gate in gates.values()))

    def test_static_pe_is_explicitly_reported_as_missing(self):
        gates = metric_evidence(summarize([item("20260828")]), {})
        self.assertEqual(gates["pe_lyr"]["candidateAvailableDateCount"], 0)
        self.assertEqual(gates["pe_lyr"]["pointInTimeVerifiedDateCount"], 0)
        self.assertIn("candidate_daily_history", gates["pe_lyr"]["missingGates"])

    def test_controlled_csi500_identity_is_preserved(self):
        candidate = {
            "schema": "guanlan.daily-composite-metric-candidate.v2",
            "indexCode": "000905.CSI", "providerIndexCode": "000905.SH",
            "formalValuation": "disabled", "desktopPublish": False,
            "frequency": "daily", "items": [item("20260828")],
        }
        report = audit(candidate, {})
        self.assertEqual(report["indexCode"], "000905.CSI")
        self.assertEqual(report["providerIndexCode"], "000905.SH")

    def test_uncontrolled_identity_is_rejected(self):
        candidate = {
            "schema": "guanlan.daily-composite-metric-candidate.v2",
            "indexCode": "000688.SH", "providerIndexCode": "000688.SH",
            "formalValuation": "disabled", "desktopPublish": False,
            "frequency": "daily", "items": [item("20260828")],
        }
        with self.assertRaisesRegex(ValueError, "state_invalid"):
            audit(candidate, {})


if __name__ == "__main__":
    unittest.main()
