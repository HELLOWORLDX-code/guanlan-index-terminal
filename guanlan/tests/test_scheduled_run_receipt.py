import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.scheduled_run_receipt import record_result


class ScheduledRunReceiptTests(unittest.TestCase):
    def test_receipt_is_append_only_compact_and_contains_no_market_values(self):
        result = {
            "status": "success", "batch_id": "batch-1", "target_trade_date": "2026-09-01",
            "success_count": 21, "fail_count": 0,
            "basic_metrics_completed_codes": ["000300.CSI", "000905.CSI"],
            "selected_cohort_id": "cohort-02-next60", "cohort_id": "cohort-02-next60",
            "cohort_audit_status": "pass", "cohort_audit_error_code": "",
            "cohort_recovery": True, "cohort_recovered_route_count": 25,
            "cohort_batch_ids": ["batch-old", "batch-1"],
            "secret": "must-not-appear", "close": 4609.18, "pe_ttm": 13.84,
            "current_valuation_candidate": {
                "status": "candidate_refreshed", "trade_date": "2026-09-01",
                "artifact": "candidate.json", "desktop_publish": False,
                "metrics": {"pe_ttm": 13.84},
            },
        }
        when = datetime(2026, 9, 1, 8, 10, tzinfo=timezone.utc)
        with TemporaryDirectory() as folder:
            root = Path(folder)
            first = record_result("after-close-research", result, root=root, now=when)
            second = record_result("after-close-research", result, root=root,
                                   now=when.replace(microsecond=1))
            self.assertNotEqual(first, second)
            self.assertEqual(len(list(root.glob("*.json"))), 2)
            raw = first.read_text(encoding="utf-8")
            self.assertNotIn("must-not-appear", raw)
            self.assertNotIn("4609.18", raw)
            self.assertNotIn("13.84", raw)
            body = json.loads(raw)
            self.assertEqual(body["schema"], "guanlan.scheduled-run-receipt.v1")
            self.assertEqual(body["result"]["basic_metrics_completed_codes"], ["000300.CSI", "000905.CSI"])
            self.assertEqual(body["result"]["selected_cohort_id"], "cohort-02-next60")
            self.assertEqual(body["result"]["cohort_audit_status"], "pass")
            self.assertTrue(body["result"]["cohort_recovery"])
            self.assertEqual(body["result"]["cohort_recovered_route_count"], 25)
            self.assertEqual(body["result"]["cohort_batch_ids"], ["batch-old", "batch-1"])
            self.assertFalse(body["result"]["current_valuation_candidate"]["desktop_publish"])

    def test_invalid_task_or_naive_time_is_rejected(self):
        with TemporaryDirectory() as folder:
            with self.assertRaises(ValueError):
                record_result("../bad", {}, root=Path(folder), now=datetime.now(timezone.utc))
            with self.assertRaises(ValueError):
                record_result("valid", {}, root=Path(folder), now=datetime(2026, 9, 1))


if __name__ == "__main__":
    unittest.main()
