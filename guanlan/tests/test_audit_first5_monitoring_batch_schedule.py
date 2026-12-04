"""Offline tests for the scheduled first-five batch selection entrypoint."""
from __future__ import annotations

import importlib.util
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


PROJECT_ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "audit_first5_monitoring_batch",
    PROJECT_ROOT / "tools" / "audit_first5_monitoring_batch.py",
)
assert SPEC and SPEC.loader
audit_batch = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(audit_batch)


class FirstFiveScheduledBatchSelectionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tempdir = tempfile.TemporaryDirectory()
        self.root = Path(self.tempdir.name)
        self.database = self.root / "guanlan_mvp.db"
        connection = sqlite3.connect(self.database)
        try:
            connection.execute(
                "CREATE TABLE daily_update_batches(batch_id TEXT, target_trade_date TEXT, mode TEXT, started_at TEXT)"
            )
            connection.executemany(
                "INSERT INTO daily_update_batches VALUES(?,?,?,?)",
                [
                    ("11111111-1111-1111-1111-111111111111", "20260817", "scheduled", "2026-08-17T16:00:00"),
                    ("22222222-2222-2222-2222-222222222222", "20260817", "manual", "2026-08-17T16:10:00"),
                    ("33333333-3333-3333-3333-333333333333", "20260817", "scheduled", "2026-08-17T16:20:00"),
                ],
            )
            connection.commit()
        finally:
            connection.close()

    def tearDown(self) -> None:
        root = self.root
        self.tempdir.cleanup()
        self.assertFalse(root.exists(), "temporary schedule fixtures must be removable")

    def test_latest_scheduled_batch_is_selected_for_the_exact_trade_date(self) -> None:
        self.assertEqual(
            audit_batch.latest_scheduled_batch_id("20260817", database=self.database),
            "33333333-3333-3333-3333-333333333333",
        )

    def test_missing_or_invalid_trade_date_never_falls_back_to_another_batch(self) -> None:
        self.assertIsNone(audit_batch.latest_scheduled_batch_id("20260816", database=self.database))
        self.assertIsNone(audit_batch.latest_scheduled_batch_id("not-a-date", database=self.database))

    def test_audit_returns_a_complete_failure_envelope_when_routes_are_unavailable(self) -> None:
        with patch.object(audit_batch, "_routes", return_value=({}, "first5_routes_unavailable")):
            result = audit_batch.audit("44444444-4444-4444-4444-444444444444", database=self.database)
        self.assertEqual(set(result), audit_batch.AUDIT_KEYS)
        self.assertEqual(result["status"], "fail")
        self.assertEqual(result["error_code"], "first5_routes_unavailable")
        self.assertEqual(result["formal_valuation"], "disabled")

    def test_manual_backfill_cannot_authorize_the_automatic_first_five_gate(self) -> None:
        rows = {
            "batch_id": "55555555-5555-5555-5555-555555555555",
            "batch": ("20260817", "success", "manual-backfill", 5, 0),
            "items": [], "receipts": [], "daily": [], "runs": [], "valuation_count": 0,
        }
        error, target, receipt_count, safe_rows = audit_batch._validate(rows, {})
        self.assertEqual(error, "batch_not_clean_success")
        self.assertEqual(target, "20260817")
        self.assertEqual(receipt_count, 0)
        self.assertEqual(safe_rows, [])
    def test_audit_returns_a_complete_success_envelope_for_a_clean_first_five_batch(self) -> None:
        batch_id = "55555555-5555-5555-5555-555555555555"
        routes = {
            "000300.CSI": {"provider_code": "000300.CSI", "variant": "PR"},
            "000905.CSI": {"provider_code": "000905.CSI", "variant": "PR"},
            "000922.CSI": {"provider_code": "000922.CSI", "variant": "PR"},
            "H30269.CSI": {"provider_code": "H30269.CSI", "variant": "PR"},
            "399971.SZ": {"provider_code": "399971.SZ", "variant": "PR"},
        }
        digest = "a" * 64
        rows = {
            "batch_id": batch_id,
            "batch": ("20260817", "success", "scheduled", 5, 0),
            "items": [(code, "20260817", "updated", "", digest) for code in routes],
            "receipts": [
                (code, route["provider_code"], "PR", "accepted", "tushare_entitled", "index_daily", "20260817", "20260817", digest)
                for code, route in routes.items()
            ],
            "daily": [(code, route["provider_code"], "PR", "20260817", "accepted", digest) for code, route in routes.items()],
            "runs": [(batch_id, "20260817", "success", 5, 0, 0, "", "scheduled", "2026-08-17T16:00:00Z", "2026-08-17T16:05:00Z")],
            "valuation_count": 0,
        }
        with patch.object(audit_batch, "_routes", return_value=(routes, "")), patch.object(
            audit_batch, "_read_batch", return_value=(rows, "")
        ), patch.object(
            audit_batch, "verify_first5_tushare_license_bundle", return_value=type("Verdict", (), {"license_status": "tushare_entitled"})()
        ):
            result = audit_batch.audit(batch_id, database=self.database)
        self.assertEqual(set(result), audit_batch.AUDIT_KEYS)
        self.assertEqual(result["status"], "pass")
        self.assertEqual(result["exit_code"], 0)
        self.assertEqual(result["route_count"], 5)
        self.assertEqual(result["receipt_count"], 5)
        self.assertEqual(result["formal_valuation"], "disabled")

    def test_mismatched_update_run_fails_closed(self) -> None:
        rows = {
            "batch_id": "expected-batch",
            "batch": ("20260817", "success", "scheduled", 5, 0),
            "items": [], "receipts": [], "daily": [],
            "runs": [("other-batch", "20260817", "success", 5, 0, 0, "", "scheduled", "started", "ended")],
            "valuation_count": 0,
        }
        error, target, receipt_count, safe_rows = audit_batch._validate(rows, {})
        self.assertEqual(error, "update_run_linkage_mismatch")
        self.assertEqual(target, "20260817")
        self.assertEqual(receipt_count, 0)
        self.assertEqual(safe_rows, [])

    def test_scheduled_audit_requires_the_signed_desktop_status_and_market_before_rollout_audit(self) -> None:
        script = (PROJECT_ROOT / "tools" / "run_first5_monitoring_audit.ps1").read_text(encoding="utf-8-sig")
        e2e_call = "audit_first5_monitoring_e2e.py"
        batch_call = "audit_first5_monitoring_batch.py"
        self.assertIn(e2e_call, script)
        self.assertIn("desktop_market_envelope", script)
        self.assertLess(script.index(e2e_call), script.index(batch_call))


if __name__ == "__main__":
    unittest.main()
