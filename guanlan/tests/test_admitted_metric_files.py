import json
import sqlite3
import unittest

from daily_valuation.admitted_metric_files import read_admitted_metric_files
from daily_valuation.service import read_rows
from tests.test_import_metric_candidate_file import fixture
from tests.test_admit_metric_file_candidate import MetricFileAdmissionTests
from tools.admit_metric_file_candidate import admit
from tools.import_metric_candidate_file import save, validate


class AdmittedMetricFileReaderTests(MetricFileAdmissionTests):
    def test_reader_returns_reviewed_fields_and_explicit_gaps(self):
        admit(self.db, self.payload["snapshot_digest"], self.review())
        rows, error = read_admitted_metric_files(self.db, "000300.CSI")
        self.assertIsNone(error)
        self.assertEqual(rows["20260828"]["pe_ttm"]["value"], -2.5)
        self.assertEqual(rows["20260828"]["dividend_yield"]["value"], 0.0)
        self.assertTrue(rows["20260828"]["pb"]["pit_eligible"])
        self.assertEqual(rows["20260831"]["ps_ttm"]["data_status"], "missing")
        self.assertEqual(rows["20260831"]["ps_ttm"]["missing_reason"], "provider_not_published")

    def test_reader_rechecks_materialized_rows(self):
        admit(self.db, self.payload["snapshot_digest"], self.review())
        self.db.execute(
            "UPDATE metric_file_admitted_daily SET value=99 "
            "WHERE trade_date='20260828' AND metric='pb'"
        )
        rows, error = read_admitted_metric_files(self.db, "000300.CSI")
        self.assertEqual(rows, {})
        self.assertEqual(error, "admitted_metric_materialization_mismatch")

    def test_reader_rechecks_review_payload(self):
        admit(self.db, self.payload["snapshot_digest"], self.review())
        body = json.loads(self.db.execute(
            "SELECT review_payload FROM metric_file_admission"
        ).fetchone()[0])
        body["reviewed_by"] = "tampered"
        self.db.execute(
            "UPDATE metric_file_admission SET review_payload=?",
            (json.dumps(body, ensure_ascii=False, sort_keys=True, separators=(",", ":")),),
        )
        rows, error = read_admitted_metric_files(self.db, "000300.CSI")
        self.assertEqual(rows, {})
        self.assertEqual(error, "admitted_metric_admission_mismatch")

    def test_other_identity_cannot_borrow_admission(self):
        admit(self.db, self.payload["snapshot_digest"], self.review())
        rows, error = read_admitted_metric_files(self.db, "000905.CSI")
        self.assertEqual(rows, {})
        self.assertIsNone(error)


class AdmittedMetricServiceIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.executescript("""
            CREATE TABLE index_catalog(code TEXT,name TEXT);
            INSERT INTO index_catalog VALUES('000300.CSI','沪深300');
            CREATE TABLE index_daily(
              code TEXT,trade_date TEXT,close REAL,source TEXT,
              quality_status TEXT,receipt_digest TEXT,fetched_at TEXT,variant TEXT
            );
            CREATE TABLE index_metrics_daily(
              code TEXT,trade_date TEXT,metric TEXT,value REAL,
              quality_status TEXT,actual_data_date TEXT,target_trade_date TEXT,
              receipt_digest TEXT,batch_id TEXT,canonical_code TEXT,
              provider_code TEXT,variant TEXT,license_status TEXT,unit TEXT,
              source TEXT,basis TEXT,fetched_at TEXT
            );
            CREATE TABLE source_receipt(
              response_digest TEXT,batch_id TEXT,canonical_code TEXT,
              provider_code TEXT,actual_data_date TEXT,target_trade_date TEXT,
              variant TEXT,status TEXT,license_status TEXT,fetched_at TEXT
            );
        """)
        self.db.executemany(
            "INSERT INTO index_daily VALUES('000300.CSI',?,100,'price',"
            "'retained',NULL,'2026-08-31T09:00:00+00:00','PR')",
            (("20260828",), ("20260831",)),
        )
        rows = [
            {"index_code": "000300.CSI", "trade_date": "20260828", "pe_ttm": "12", "pe_lyr": "13", "pb": "1.4", "ps_ttm": "1.8", "dividend_yield": "2.5", "data_status": "normal", "missing_reason": ""},
            {"index_code": "000300.CSI", "trade_date": "20260831", "pe_ttm": "-4", "pe_lyr": "", "pb": "1.5", "ps_ttm": "1.9", "dividend_yield": "0", "data_status": "normal", "missing_reason": ""},
        ]
        csv_raw, manifest_raw = fixture(rows, pit_eligible=True)
        self.payload = validate(csv_raw, manifest_raw)
        save(self.db, self.payload)
        review = {
            "schema": "guanlan.metric-file-admission.v1",
            "snapshot_digest": self.payload["snapshot_digest"],
            "index_code": "000300.CSI",
            "review_evidence_id": "service-e2e-review",
            "reviewed_by": "independent-reviewer",
            "reviewed_at": "2026-09-02T01:00:00+00:00",
            "source_license_evidence_id": "fixture-evidence",
            "definition_id": "fixture-definition-v1",
            "source_license_accepted": True,
            "definition_accepted": True,
            "pit_accepted": True,
            "model_accepted": True,
            "formal_valuation": False,
        }
        admit(self.db, self.payload["snapshot_digest"], review)

    def test_reviewed_file_fields_enter_daily_query_without_fake_zero(self):
        rows = read_rows(self.db, "000300.CSI", include_raw=True)
        first, second = rows
        self.assertEqual(first["pe_ttm"], 12)
        self.assertEqual(first["pe_lyr"], 13)
        self.assertEqual(first["pb"], 1.4)
        self.assertEqual(first["ps_ttm"], 1.8)
        self.assertEqual(first["dividend_yield"], 2.5)
        self.assertEqual(second["dividend_yield"], 0)
        self.assertIsNone(second["pe_ttm"])
        self.assertEqual(second["raw_values"]["pe_ttm"], -4)
        self.assertIn("指数整体盈利为负", json.loads(second["missing_reason"])["pe_ttm"])
        self.assertIn("ps_ttm", second["current_valid_fields"])
        self.assertIn("dividend_yield", second["current_valid_fields"])
        # Retained price has no accepted receipt: reviewed metrics may be shown
        # in current perspective but cannot silently make this PIT-complete.
        self.assertEqual(second["pit_verified"], 0)

    def test_query_is_read_only(self):
        before = self.db.total_changes
        read_rows(self.db, "000300.CSI", include_raw=True)
        self.assertEqual(self.db.total_changes, before)

    def test_negative_same_day_monitoring_pe_is_not_replaced_by_file(self):
        self.db.execute(
            "INSERT INTO index_metrics_daily VALUES("
            "'000300.CSI','20260828','PE_TTM',-8,'accepted','20260828',"
            "'20260828','monitoring-pe','batch-1','000300.CSI','000300.SH',"
            "'PR','licensed','ratio_x','monitor','source_defined_monitoring',"
            "'2026-08-28T09:00:00+00:00')"
        )
        self.db.execute(
            "INSERT INTO source_receipt VALUES("
            "'monitoring-pe','batch-1','000300.CSI','000300.SH','20260828',"
            "'20260828','PR','accepted','licensed','2026-08-28T09:00:00+00:00')"
        )
        row = read_rows(self.db, "000300.CSI", include_raw=True)[0]
        self.assertIsNone(row["pe_ttm"])
        self.assertEqual(row["raw_values"]["pe_ttm"], -8)
        self.assertIn("指数整体盈利为负", json.loads(row["missing_reason"])["pe_ttm"])


if __name__ == "__main__":
    unittest.main()
