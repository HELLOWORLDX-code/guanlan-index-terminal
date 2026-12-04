import sqlite3
from datetime import datetime, timezone
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.scheduled_run_receipt import record_result
from tools.verify_latest_staged_rollout_receipt import verify


class LatestStagedRolloutReceiptTests(unittest.TestCase):
    def _fixture(self, root: Path):
        project = root / "project"
        data = project / "data"
        receipts_dir = root / "receipts"
        data.mkdir(parents=True)
        connection = sqlite3.connect(data / "guanlan_mvp.db")
        connection.executescript("""
            CREATE TABLE daily_update_batches(
              batch_id TEXT, target_trade_date TEXT, mode TEXT, status TEXT,
              success_count INTEGER, fail_count INTEGER);
            CREATE TABLE daily_update_items(
              batch_id TEXT, code TEXT, target_trade_date TEXT, status TEXT,
              error_code TEXT, receipt_digest TEXT);
            CREATE TABLE source_receipt(
              batch_id TEXT, code TEXT, canonical_code TEXT, variant TEXT, status TEXT,
              target_trade_date TEXT, actual_data_date TEXT, response_digest TEXT);
            CREATE TABLE index_daily(
              batch_id TEXT, code TEXT, canonical_code TEXT, variant TEXT, trade_date TEXT,
              quality_status TEXT, receipt_digest TEXT);
        """)
        batch = "batch-next60"
        connection.execute("INSERT INTO daily_update_batches VALUES(?,?,?,?,?,?)",
                           (batch, "20260901", "monitoring-cohort-02-next60", "success", 60, 0))
        for number in range(60):
            code = f"TEST{number:03d}.CSI"
            digest = f"digest-{number:03d}"
            connection.execute("INSERT INTO daily_update_items VALUES(?,?,?,?,?,?)",
                               (batch, code, "20260901", "updated", "", digest))
            connection.execute("INSERT INTO source_receipt VALUES(?,?,?,?,?,?,?,?)",
                               (batch, code, code, "PR", "accepted", "20260901", "20260901", digest))
            connection.execute("INSERT INTO index_daily VALUES(?,?,?,?,?,?,?)",
                               (batch, code, code, "PR", "20260901", "accepted", digest))
        connection.commit()
        connection.close()
        record_result("staged-rollout", {
            "status": "success", "batch_id": batch, "target_trade_date": "20260901",
            "success_count": 60, "fail_count": 0,
            "selected_cohort_id": "cohort-02-next60", "cohort_id": "cohort-02-next60",
            "cohort_audit_status": "pass", "scheduled_staged_rollout": True,
        }, root=receipts_dir, now=datetime(2026, 9, 1, 9, 26, tzinfo=timezone.utc))
        return project, receipts_dir

    def test_batch_rows_receipts_prices_and_independent_audit_must_match(self):
        with TemporaryDirectory() as folder:
            project, receipts = self._fixture(Path(folder))
            result = verify(project, receipts, lambda cohort: (cohort == "cohort-02-next60", "20260901"))
            self.assertEqual(result["status"], "pass")
            self.assertEqual(result["accepted_price_rows"], 60)
            self.assertEqual(result["independent_audit"], "verified")

    def test_missing_price_row_fails_before_independent_audit(self):
        with TemporaryDirectory() as folder:
            project, receipts = self._fixture(Path(folder))
            connection = sqlite3.connect(project / "data" / "guanlan_mvp.db")
            connection.execute("DELETE FROM index_daily WHERE code='TEST059.CSI'")
            connection.commit()
            connection.close()
            result = verify(project, receipts, lambda *_: self.fail("audit must not run"))
            self.assertEqual(result["status"], "failed")
            self.assertEqual(result["error_code"], "staged_identity_set_mismatch")

    def test_old_or_wrong_independent_audit_date_is_rejected(self):
        with TemporaryDirectory() as folder:
            project, receipts = self._fixture(Path(folder))
            result = verify(project, receipts, lambda _cohort: (True, "20260831"))
            self.assertEqual(result["status"], "failed")
            self.assertEqual(result["error_code"], "staged_independent_audit_not_passed")

    def test_multi_batch_recovery_is_verified_by_its_revalidated_cohort_audit(self):
        with TemporaryDirectory() as folder:
            project, receipts = self._fixture(Path(folder))
            record_result("staged-rollout", {
                "status": "success", "batch_id": "new-35", "target_trade_date": "20260901",
                "success_count": 60, "fail_count": 0, "cohort_recovery": True,
                "cohort_recovered_route_count": 25,
                "cohort_batch_ids": ["old-60", "old-35", "new-35"],
                "selected_cohort_id": "cohort-02-next60", "cohort_id": "cohort-02-next60",
                "cohort_audit_status": "pass", "scheduled_staged_rollout": True,
            }, root=receipts, now=datetime(2026, 9, 1, 10, 30, tzinfo=timezone.utc))
            result = verify(project, receipts, lambda cohort: (cohort == "cohort-02-next60", "20260901"))
            self.assertEqual("pass", result["status"])
            self.assertTrue(result["recovery"])
            self.assertEqual(60, result["accepted_price_rows"])
            self.assertEqual(["old-60", "old-35", "new-35"], result["batch_ids"])

    def test_multi_batch_recovery_rejects_unbound_or_wrong_audit(self):
        with TemporaryDirectory() as folder:
            project, receipts = self._fixture(Path(folder))
            record_result("staged-rollout", {
                "status": "success", "batch_id": "not-last", "target_trade_date": "20260901",
                "success_count": 60, "fail_count": 0, "cohort_recovery": True,
                "cohort_recovered_route_count": 25,
                "cohort_batch_ids": ["old", "last"],
                "selected_cohort_id": "cohort-02-next60", "cohort_id": "cohort-02-next60",
                "cohort_audit_status": "pass", "scheduled_staged_rollout": True,
            }, root=receipts, now=datetime(2026, 9, 1, 10, 30, tzinfo=timezone.utc))
            result = verify(project, receipts, lambda *_: self.fail("unbound recovery must fail first"))
            self.assertEqual("staged_recovery_scope_invalid", result["error_code"])


if __name__ == "__main__":
    unittest.main()
