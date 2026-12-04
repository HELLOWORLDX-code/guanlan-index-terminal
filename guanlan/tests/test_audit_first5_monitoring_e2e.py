"""Offline regression tests for the first-five post-run acceptance audit."""
from __future__ import annotations

import base64
import hashlib
import hmac
import importlib.util
import json
import sqlite3
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))
from credential_store import _crypt_protect

SPEC = importlib.util.spec_from_file_location("audit_first5_monitoring_e2e", PROJECT_ROOT / "tools" / "audit_first5_monitoring_e2e.py")
assert SPEC and SPEC.loader
audit = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(audit)


class FirstFiveMonitoringAuditTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tempdir = tempfile.TemporaryDirectory()
        self.root = Path(self.tempdir.name)
        self.trade_date = "20260814"
        self._write_database()

    def tearDown(self) -> None:
        root = self.root
        self.tempdir.cleanup()
        self.assertFalse(root.exists(), "temporary audit fixtures must be removable")

    def _write_database(self) -> None:
        data = self.root / "data"
        data.mkdir()
        connection = sqlite3.connect(data / "guanlan_mvp.db")
        try:
            connection.executescript(
                """
                CREATE TABLE daily_update_batches(batch_id TEXT, status TEXT, success_count INTEGER, fail_count INTEGER, target_trade_date TEXT, mode TEXT, started_at TEXT);
                CREATE TABLE daily_update_items(batch_id TEXT, code TEXT, status TEXT, target_trade_date TEXT, receipt_digest TEXT, error_code TEXT);
                CREATE TABLE source_receipt(batch_id TEXT, code TEXT, canonical_code TEXT, provider_code TEXT, variant TEXT, license_status TEXT, status TEXT, target_trade_date TEXT, actual_data_date TEXT, response_digest TEXT);
                CREATE TABLE index_daily(batch_id TEXT, code TEXT, trade_date TEXT, canonical_code TEXT, provider_code TEXT, variant TEXT, receipt_digest TEXT, quality_status TEXT, close REAL, prev_close REAL);
                CREATE TABLE valuation_daily(id INTEGER);
                CREATE TABLE update_runs(id INTEGER PRIMARY KEY, batch_id TEXT, target_trade_date TEXT, status TEXT, success_count INTEGER, fail_count INTEGER, retry_count INTEGER, error_code TEXT, mode TEXT, started_at TEXT, ended_at TEXT);
                """
            )
            connection.execute("INSERT INTO daily_update_batches VALUES(?,?,?,?,?,?,?)", ("batch-1", "success", 5, 0, self.trade_date, "scheduled", "2026-08-14T16:00:00"))
            connection.execute("INSERT INTO update_runs(batch_id,target_trade_date,status,success_count,fail_count,retry_count,error_code,mode,started_at,ended_at) VALUES(?,?,?,?,?,?,?,?,?,?)", ("batch-1", self.trade_date, "success", 5, 0, 0, "", "scheduled", "2026-08-14T16:00:00", "2026-08-14T16:05:00"))
            for ordinal, (code, provider) in enumerate(audit.FIRST_FIVE.items(), start=1):
                digest = f"digest-{code}"
                connection.execute("INSERT INTO daily_update_items VALUES(?,?,?,?,?,?)", ("batch-1", code, "updated", self.trade_date, digest, ""))
                connection.execute("INSERT INTO source_receipt VALUES(?,?,?,?,?,?,?,?,?,?)", ("batch-1", code, code, provider, "PR", "tushare_entitled", "accepted", self.trade_date, self.trade_date, digest))
                previous_close = 99.0 + ordinal
                close = previous_close + 1.0
                connection.execute("INSERT INTO index_daily VALUES(?,?,?,?,?,?,?,?,?,?)", ("batch-1", code, self.trade_date, code, provider, "PR", digest, "accepted", close, previous_close))
            connection.commit()
        finally:
            connection.close()

    def _write_status(self, *, generated_at: datetime | None = None, target_date: str | None = None, state: str = "updated", v3: bool = False) -> None:
        directory = self.root / "runtime" / "desktop_monitoring_status"
        directory.mkdir(parents=True)
        key = b"a" * 32
        (directory / "monitoring-status-key.dpapi.json").write_text(json.dumps({"schema": audit.STATUS_KEY_SCHEMA, "protectedKeyBase64": base64.b64encode(_crypt_protect(key)).decode("ascii")}), encoding="utf-8")
        now = datetime.now(timezone.utc)
        generated = generated_at or now - timedelta(minutes=1)
        entries = [
            {"canonicalId": identifier, "monitoringState": state, "reasonCode": "updated_monitoring_only", "targetTradeDate": target_date or self.trade_date}
            for identifier in sorted(audit.FIRST_FIVE_DESKTOP_IDS)
        ]
        if v3:
            entries = [
                {**entry, "lastValidTradeDate": entry["targetTradeDate"], "retryCount": 0}
                for entry in entries
            ] + [
                {"canonicalId": f"TEST{index:03d}", "monitoringState": "waiting", "reasonCode": "monitoring_not_enabled", "targetTradeDate": "", "lastValidTradeDate": "", "retryCount": 0}
                for index in range(294)
            ]
        payload = {
            "schema": audit.STATUS_PAYLOAD_SCHEMA_V3 if v3 else audit.STATUS_PAYLOAD_SCHEMA,
            "generatedAt": generated.isoformat().replace("+00:00", "Z"),
            "expiresAt": (now + timedelta(hours=24)).isoformat().replace("+00:00", "Z"),
            "entries": entries,
        }
        if v3:
            payload["rollout"] = {"activeRouteCount": 5, "completedCohortCount": 1, "nextStage": "mvp20", "nextStageRouteCount": 20, "nextStageState": "ready", "formalState": "disabled"}
        raw = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
        envelope = {
            "schema": audit.STATUS_ENVELOPE_SCHEMA,
            "payloadBase64": base64.b64encode(raw).decode("ascii"),
            "payloadSha256": hashlib.sha256(raw).hexdigest(),
            "hmacSha256": hmac.new(key, raw, hashlib.sha256).hexdigest(),
        }
        (directory / "monitoring-status.envelope.json").write_text(json.dumps(envelope, sort_keys=True), encoding="utf-8")
        self._write_market(directory, key, generated, now + timedelta(hours=24), target_date or self.trade_date)

    def _write_market(
        self,
        directory: Path,
        key: bytes,
        generated_at: datetime,
        expires_at: datetime,
        data_date: str,
    ) -> None:
        connection = sqlite3.connect(self.root / "data" / "guanlan_mvp.db")
        try:
            rows = connection.execute(
                "SELECT code, close, prev_close FROM index_daily WHERE batch_id=? ORDER BY code",
                ("batch-1",),
            ).fetchall()
        finally:
            connection.close()
        entries = []
        for code, close, previous_close in rows:
            identifier = audit.FIRST_FIVE_DESKTOP_ID_BY_CODE[code]
            entries.append(
                {
                    "canonicalId": identifier,
                    "dataDate": data_date,
                    "close": close,
                    "previousClose": previous_close,
                    "percentChange": round((close - previous_close) / previous_close * 100.0, 6),
                }
            )
        payload = {
            "schema": audit.MARKET_PAYLOAD_SCHEMA,
            "generatedAt": generated_at.isoformat().replace("+00:00", "Z"),
            "expiresAt": expires_at.isoformat().replace("+00:00", "Z"),
            "entries": entries,
        }
        raw = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
        envelope = {
            "schema": audit.MARKET_ENVELOPE_SCHEMA,
            "payloadBase64": base64.b64encode(raw).decode("ascii"),
            "payloadSha256": hashlib.sha256(raw).hexdigest(),
            "hmacSha256": hmac.new(key, raw, hashlib.sha256).hexdigest(),
        }
        (directory / "monitoring-market.envelope.json").write_text(json.dumps(envelope, sort_keys=True), encoding="utf-8")

    def test_valid_batch_and_matching_signed_desktop_status_pass(self) -> None:
        self._write_status()
        result = audit.audit_first5_monitoring(self.root, self.trade_date)
        self.assertEqual(result["status"], "pass")
        self.assertEqual(result["desktop_status_envelope"], "verified")
        self.assertEqual(result["desktop_market_envelope"], "verified")

    def test_valid_v3_status_with_restricted_rollout_contract_passes(self) -> None:
        self._write_status(v3=True)
        result = audit.audit_first5_monitoring(self.root, self.trade_date)
        self.assertEqual(result["status"], "pass")

    def test_missing_desktop_market_projection_fails_closed(self) -> None:
        self._write_status()
        (self.root / "runtime" / "desktop_monitoring_status" / "monitoring-market.envelope.json").unlink()
        with self.assertRaisesRegex(ValueError, "desktop_market_envelope_invalid"):
            audit.audit_first5_monitoring(self.root, self.trade_date)

    def test_stale_first_five_market_date_fails_closed(self) -> None:
        self._write_status()
        directory = self.root / "runtime" / "desktop_monitoring_status"
        key = b"a" * 32
        now = datetime.now(timezone.utc)
        self._write_market(directory, key, now - timedelta(minutes=1), now + timedelta(hours=24), "20260813")
        with self.assertRaisesRegex(ValueError, "desktop_market_trade_date_invalid"):
            audit.audit_first5_monitoring(self.root, self.trade_date)

    def test_signed_market_values_must_match_the_accepted_database_batch(self) -> None:
        self._write_status()
        directory = self.root / "runtime" / "desktop_monitoring_status"
        key = b"a" * 32
        now = datetime.now(timezone.utc)
        connection = sqlite3.connect(self.root / "data" / "guanlan_mvp.db")
        try:
            connection.execute("UPDATE index_daily SET close=? WHERE batch_id=? AND code=?", (102.0, "batch-1", "000300.CSI"))
            connection.commit()
        finally:
            connection.close()
        with self.assertRaisesRegex(ValueError, "desktop_market_value_mismatch"):
            audit.audit_first5_monitoring(self.root, self.trade_date)

    def test_future_generated_desktop_status_fails_closed(self) -> None:
        self._write_status(generated_at=datetime.now(timezone.utc) + timedelta(minutes=6))
        with self.assertRaisesRegex(ValueError, "desktop_status_future_generated"):
            audit.audit_first5_monitoring(self.root, self.trade_date)

    def test_non_updated_desktop_status_fails_closed(self) -> None:
        self._write_status(state="waiting")
        with self.assertRaisesRegex(ValueError, "desktop_status_contract_invalid"):
            audit.audit_first5_monitoring(self.root, self.trade_date)

    def test_mismatched_receipt_identity_fails_closed(self) -> None:
        self._write_status()
        connection = sqlite3.connect(self.root / "data" / "guanlan_mvp.db")
        try:
            connection.execute(
                "UPDATE source_receipt SET provider_code=? WHERE batch_id=? AND code=?",
                ("000300.SH", "batch-1", "000905.CSI"),
            )
            connection.commit()
        finally:
            connection.close()
        with self.assertRaisesRegex(ValueError, "receipt_provider_invalid"):
            audit.audit_first5_monitoring(self.root, self.trade_date)

    def test_unlinked_price_receipt_digest_fails_closed(self) -> None:
        self._write_status()
        connection = sqlite3.connect(self.root / "data" / "guanlan_mvp.db")
        try:
            connection.execute(
                "UPDATE index_daily SET receipt_digest=? WHERE batch_id=? AND code=?",
                ("different-receipt", "batch-1", "000300.CSI"),
            )
            connection.commit()
        finally:
            connection.close()
        with self.assertRaisesRegex(ValueError, "price_contract_invalid"):
            audit.audit_first5_monitoring(self.root, self.trade_date)

    def test_any_formal_valuation_record_fails_closed(self) -> None:
        self._write_status()
        connection = sqlite3.connect(self.root / "data" / "guanlan_mvp.db")
        try:
            connection.execute("INSERT INTO valuation_daily VALUES(?)", (1,))
            connection.commit()
        finally:
            connection.close()
        with self.assertRaisesRegex(ValueError, "formal_valuation_must_remain_disabled"):
            audit.audit_first5_monitoring(self.root, self.trade_date)

    def test_mismatched_update_run_fails_closed(self) -> None:
        self._write_status()
        connection = sqlite3.connect(self.root / "data" / "guanlan_mvp.db")
        try:
            connection.execute("UPDATE update_runs SET target_trade_date=? WHERE batch_id=?", ("20260815", "batch-1"))
            connection.commit()
        finally:
            connection.close()
        with self.assertRaisesRegex(ValueError, "update_run_linkage_invalid"):
            audit.audit_first5_monitoring(self.root, self.trade_date)


if __name__ == "__main__":
    unittest.main()
