"""Offline checks for the read-only staged-cohort completion auditor."""
from __future__ import annotations

import hashlib
import sqlite3
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from license_evidence import LicenseVerdict
from tools import audit_monitoring_rollout_cohort as auditor


COHORT = "cohort-01-mvp20"
CODES = ["000001.SH", "000016.SH"]
BATCH = "11111111-1111-1111-1111-111111111111"
TARGET = "20260814"


class MonitoringRolloutCohortAuditTests(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.database = Path(self.directory.name) / "cohort.db"
        self._load_plan = auditor.load_plan
        self._scope = auditor.verify_monitoring_300_scope
        self._route = auditor.monitoring_route
        auditor.load_plan = lambda: ({COHORT: list(CODES)}, "")
        auditor.verify_monitoring_300_scope = lambda current=None: LicenseVerdict("tushare_entitled", "", "test-evidence")
        auditor.monitoring_route = lambda code: ({"provider_code": code, "variant": "PR"}, "") if code in CODES else (None, "route_not_authorized")
        self._create_database()

    def tearDown(self) -> None:
        auditor.load_plan = self._load_plan
        auditor.verify_monitoring_300_scope = self._scope
        auditor.monitoring_route = self._route
        self.directory.cleanup()

    def _create_database(self) -> None:
        connection = sqlite3.connect(self.database)
        try:
            connection.executescript(
                """
                CREATE TABLE daily_update_batches(batch_id TEXT, target_trade_date TEXT, status TEXT, mode TEXT, success_count INTEGER, fail_count INTEGER);
                CREATE TABLE daily_update_items(batch_id TEXT, code TEXT, target_trade_date TEXT, status TEXT, error_code TEXT, receipt_digest TEXT);
                CREATE TABLE source_receipt(batch_id TEXT, canonical_code TEXT, provider_code TEXT, variant TEXT, status TEXT, license_status TEXT, api_or_file TEXT, target_trade_date TEXT, actual_data_date TEXT, response_digest TEXT);
                CREATE TABLE index_daily(batch_id TEXT, canonical_code TEXT, provider_code TEXT, variant TEXT, trade_date TEXT, quality_status TEXT, receipt_digest TEXT);
                CREATE TABLE valuation_daily(id INTEGER);
                """
            )
            connection.execute(
                "INSERT INTO daily_update_batches VALUES(?,?,?,?,?,?)",
                (BATCH, TARGET, "success", f"monitoring-{COHORT}", len(CODES), 0),
            )
            for index, code in enumerate(CODES):
                digest = f"{index + 1:064x}"
                connection.execute("INSERT INTO daily_update_items VALUES(?,?,?,?,?,?)", (BATCH, code, TARGET, "updated", "", digest))
                connection.execute("INSERT INTO source_receipt VALUES(?,?,?,?,?,?,?,?,?,?)", (BATCH, code, code, "PR", "accepted", "tushare_entitled", "index_daily", TARGET, TARGET, digest))
                connection.execute("INSERT INTO index_daily VALUES(?,?,?,?,?,?,?)", (BATCH, code, code, "PR", TARGET, "accepted", digest))
            connection.commit()
        finally:
            connection.close()

    def test_clean_cohort_generates_a_monitoring_only_pass_without_database_mutation(self) -> None:
        before = hashlib.sha256(self.database.read_bytes()).hexdigest()
        result = auditor.audit(COHORT, BATCH, database=self.database, now=datetime(2026, 8, 16, tzinfo=timezone.utc))
        after = hashlib.sha256(self.database.read_bytes()).hexdigest()
        self.assertEqual(before, after)
        self.assertEqual(result["status"], "pass")
        self.assertEqual(result["route_count"], 2)
        self.assertEqual(result["receipt_count"], 2)
        self.assertTrue(result["monitoring_only"])
        self.assertEqual(result["formal_valuation"], "disabled")
        self.assertEqual(len(str(result["evidence_digest"])), 64)

    def test_mismatched_batch_receipt_fails_closed(self) -> None:
        connection = sqlite3.connect(self.database)
        try:
            connection.execute("UPDATE index_daily SET receipt_digest=? WHERE canonical_code=?", ("f" * 64, CODES[0]))
            connection.commit()
        finally:
            connection.close()
        result = auditor.audit(COHORT, BATCH, database=self.database, now=datetime(2026, 8, 16, tzinfo=timezone.utc))
        self.assertEqual(result["status"], "fail")
        self.assertEqual(result["error_code"], "cohort_receipt_or_identity_mismatch")
        self.assertEqual(result["receipt_count"], 0)

    def test_incomplete_retry_audit_keeps_real_date_and_completed_count(self) -> None:
        partial = {
            "status": "incomplete", "error_code": "", "trade_date": TARGET,
            "batch_ids": [BATCH], "pending_codes": [CODES[1]],
            "receipt_rows": [{"canonical_code": CODES[0], "batch_id": BATCH,
                              "receipt_digest": "1" * 64}],
        }
        with patch("tools.monitoring_retry_chain.inspect_chain", return_value=partial):
            result = auditor.audit_retry_chain_cohort(
                COHORT, [BATCH], database=self.database,
                now=datetime(2026, 8, 16, tzinfo=timezone.utc),
            )
        self.assertEqual(result["status"], "fail")
        self.assertEqual(result["error_code"], "retry_chain_incomplete")
        self.assertEqual(result["trade_date"], TARGET)
        self.assertEqual(result["route_count"], 2)
        self.assertEqual(result["receipt_count"], 1)

    def test_first_mvp20_composite_audit_joins_scheduled_first5_and_new_routes_without_duplicates(self) -> None:
        cohort_codes = list(auditor.FIRST_FIVE[:4]) + [f"NEW{index:02d}.CSI" for index in range(16)]
        first5_batch, expansion_batch = "first5-scheduled-batch", "mvp20-expansion-batch"
        auditor.load_plan = lambda: ({COHORT: cohort_codes}, "")
        auditor.monitoring_route = lambda code: (
            {"provider_code": code, "variant": "PR"}, ""
        ) if code in set(auditor.FIRST_FIVE) | set(cohort_codes) else (None, "route_not_authorized")
        connection = sqlite3.connect(self.database)
        try:
            connection.executescript("DELETE FROM daily_update_batches; DELETE FROM daily_update_items; DELETE FROM source_receipt; DELETE FROM index_daily;")
            connection.execute("INSERT INTO daily_update_batches VALUES(?,?,?,?,?,?)", (first5_batch, TARGET, "success", "scheduled", 5, 0))
            connection.execute("INSERT INTO daily_update_batches VALUES(?,?,?,?,?,?)", (expansion_batch, TARGET, "success", f"monitoring-{COHORT}-expansion", 16, 0))
            for index, code in enumerate(auditor.FIRST_FIVE + tuple(cohort_codes[4:])):
                batch = first5_batch if code in auditor.FIRST_FIVE else expansion_batch
                digest = f"{index + 1:064x}"
                connection.execute("INSERT INTO daily_update_items VALUES(?,?,?,?,?,?)", (batch, code, TARGET, "updated", "", digest))
                connection.execute("INSERT INTO source_receipt VALUES(?,?,?,?,?,?,?,?,?,?)", (batch, code, code, "PR", "accepted", "tushare_entitled", "index_daily", TARGET, TARGET, digest))
                connection.execute("INSERT INTO index_daily VALUES(?,?,?,?,?,?,?)", (batch, code, code, "PR", TARGET, "accepted", digest))
            connection.commit()
        finally:
            connection.close()
        result = auditor.audit_first_cohort_expansion(COHORT, first5_batch, expansion_batch, database=self.database, now=datetime(2026, 8, 16, tzinfo=timezone.utc))
        self.assertEqual(result["schema"], "guanlan-monitoring-cohort-audit-v3")
        self.assertEqual(result["status"], "pass")
        self.assertEqual(result["route_count"], 20)
        self.assertEqual(result["receipt_count"], 20)


if __name__ == "__main__":
    unittest.main()
