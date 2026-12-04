from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.verify_three_index_daily_chart import (
    AUDITED_INDEX_CODES, MIN_RANDOM_DATES_PER_INDEX, assert_acceptance,
)


class ThreeIndexDailyChartAuditTests(unittest.TestCase):
    def test_three_indices_have_admitted_daily_metric_routes(self):
        from daily_valuation.metric_history_backfill import ROUTES

        self.assertEqual(AUDITED_INDEX_CODES, ("000300.CSI", "000905.CSI", "000016.SH"))
        self.assertEqual(len(set(AUDITED_INDEX_CODES)), 3)
        self.assertTrue(set(AUDITED_INDEX_CODES).issubset(ROUTES))

    def test_acceptance_requires_twenty_unique_dates_and_full_daily_parity(self):
        base = {
            "priceDays": 25, "sampledDates": [f"2026-01-{day:02d}" for day in range(1, 21)],
            "valueParity": True, "dailyContractFieldChecks": 25,
            "latestContractFieldCheck": True, "completenessContractFieldCheck": True,
            "rankChecks": 20, "bandChecks": 20, "formalReleaseAccepted": False,
        }
        results = [{**base, "indexCode": code} for code in AUDITED_INDEX_CODES]
        assert_acceptance(results)
        self.assertEqual(MIN_RANDOM_DATES_PER_INDEX, 20)
        results[0] = {**results[0], "sampledDates": results[0]["sampledDates"][:19]}
        with self.assertRaises(AssertionError):
            assert_acceptance(results)


if __name__ == "__main__":
    unittest.main()
