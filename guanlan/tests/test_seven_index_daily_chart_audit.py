from pathlib import Path
import sys
import unittest


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from daily_valuation.metric_history_backfill import ROUTES
from tools.verify_seven_index_daily_chart import AUDITED_INDEX_CODES, FIELD_KEYS, run


class SevenIndexDailyChartAuditTests(unittest.TestCase):
    def test_every_admitted_history_route_is_in_the_extended_audit(self):
        self.assertEqual(set(AUDITED_INDEX_CODES), set(ROUTES))
        self.assertEqual(len(AUDITED_INDEX_CODES), 7)
        self.assertNotIn("930903.CSI", AUDITED_INDEX_CODES)

    def test_field_coverage_never_claims_unavailable_ps_or_dividend_and_limits_pit_scope(self):
        result = run()
        for item in result["indices"]:
            coverage = item["fieldCoverage"]
            self.assertEqual(set(coverage["rawValueDays"]), set(FIELD_KEYS))
            self.assertEqual(coverage["rawValueDays"]["ps_ttm"], 0)
            self.assertEqual(coverage["rawValueDays"]["dividend_yield"], 0)
            expected_pit = 2 if item["indexCode"] in {"000300.CSI", "000905.CSI"} else 0
            self.assertEqual(coverage["pointInTimeAdmittedDays"]["pe_ttm"], expected_pit)
            self.assertEqual(coverage["pointInTimeAdmittedDays"]["pb"], expected_pit)
            self.assertIn("ps_ttm", coverage["missingSourceMetrics"])
            self.assertIn("dividend_yield", coverage["missingSourceMetrics"])

    def test_delayed_indices_keep_their_actual_latest_date_and_gap(self):
        by_code = {item["indexCode"]: item for item in run()["indices"]}
        for code in ("399001.SZ", "399005.SZ"):
            item = by_code[code]
            self.assertEqual(item["latestDate"], "2026-08-31")
            self.assertIn("2026-09-01", item["historicalMissingDates"])
            self.assertIn("2026-09-02", item["pendingCurrentDates"])
            self.assertTrue(item["valueParity"])
        for code in ("000300.CSI", "000905.CSI", "000016.SH", "399006.SZ", "000001.SH"):
            self.assertEqual(by_code[code]["latestDate"], "2026-09-01")


if __name__ == "__main__":
    unittest.main()
