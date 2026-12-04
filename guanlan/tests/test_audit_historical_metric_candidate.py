from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from tools.audit_historical_metric_candidate import compare, coverage


class HistoricalMetricAuditTests(unittest.TestCase):
    def test_compare_uses_exact_dates_and_reports_errors(self) -> None:
        items = [
            {"tradeDate": "20260101", "pe_ttm": {"value": 10.0},
             "pe_ttm_loss_adjusted": {"value": 10.05}, "pb": {"value": 2.0}},
            {"tradeDate": "20260102", "pe_ttm": {"value": 20.0},
             "pe_ttm_loss_adjusted": {"value": None}, "pb": {"value": None}},
        ]
        official = {("20260101", "PE_TTM"): 10.1, ("20260101", "PB"): 2.0,
                    ("20260103", "PE_TTM"): 99.0}
        result = compare(items, official)
        self.assertEqual(result["pe_ttm"]["overlapDateCount"], 1)
        self.assertLess(result["pe_ttm"]["medianRelativeErrorPercent"], 1)
        self.assertEqual(result["pb"]["withinOnePercentCount"], 1)
        self.assertEqual(result["pe_ttm_loss_adjusted"]["withinOnePercentCount"], 1)

    def test_monthly_anchor_points_never_claim_daily_chart_eligibility(self) -> None:
        items = [
            {"tradeDate": "20260130", "pe_ttm": {"value": 10.0, "coveragePercent": 98.0},
             "pb": {"value": 1.2, "coveragePercent": 100.0},
             "ps_ttm": {"value": 1.5, "coveragePercent": 99.0},
             "dividend_yield_ttm": {"value": 2.0, "coveragePercent": 90.0}},
            {"tradeDate": "20260227", "pe_ttm": {"value": 11.0, "coveragePercent": 97.0},
             "pb": {"value": 1.3, "coveragePercent": 100.0},
             "ps_ttm": {"value": 1.6, "coveragePercent": 99.5},
             "dividend_yield_ttm": {"value": 2.1, "coveragePercent": 91.0}},
        ]
        result = coverage(items)
        self.assertEqual(result["frequencyClassification"], "anchor_points")
        self.assertFalse(result["dailyChartEligible"])
        self.assertEqual(result["metrics"]["ps_ttm"]["availableDateCount"], 2)
        self.assertEqual(result["metrics"]["dividend_yield_ttm"]["minimumCoveragePercent"], 90.0)

    def test_daily_dates_are_classified_separately(self) -> None:
        result = coverage([
            {"tradeDate": "20260105", "pb": {"value": 1.0}},
            {"tradeDate": "20260106", "pb": {"value": 1.1}},
            {"tradeDate": "20260107", "pb": {"value": 1.2}},
        ])
        self.assertEqual(result["frequencyClassification"], "daily")
        self.assertTrue(result["dailyChartEligible"])

    def test_unsorted_or_duplicate_dates_fail_closed(self) -> None:
        with self.assertRaisesRegex(ValueError, "unique_sorted"):
            coverage([{"tradeDate": "20260106"}, {"tradeDate": "20260105"}])
        with self.assertRaisesRegex(ValueError, "unique_sorted"):
            coverage([{"tradeDate": "20260105"}, {"tradeDate": "20260105"}])


if __name__ == "__main__":
    unittest.main()
