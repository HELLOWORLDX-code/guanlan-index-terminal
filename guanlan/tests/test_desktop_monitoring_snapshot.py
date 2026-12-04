"""Token-free tests for the native-shell monitoring status envelope."""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import sqlite3
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

PROJECT_ROOT = Path(__file__).resolve().parents[1]
import sys

sys.path.insert(0, str(PROJECT_ROOT))
import desktop_monitoring_snapshot as snapshot
import guanlan_update_worker as worker


class DesktopMonitoringSnapshotTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tempdir = tempfile.TemporaryDirectory()
        self.root = Path(self.tempdir.name)
        self.db = self.root / "monitoring.db"
        self.original_runtime_db = snapshot.RUNTIME_DB
        self.original_rollout = snapshot._resolve_rollout_state
        snapshot.RUNTIME_DB = self.db
        snapshot._resolve_rollout_state = lambda: {
            "activeRouteCount": 5,
            "completedCohortCount": 1,
            "nextStage": "mvp20",
            "nextStageRouteCount": 20,
            "nextStageState": "ready",
            "formalState": "disabled",
        }
        connection = sqlite3.connect(self.db)
        try:
            connection.executescript(
                """
                CREATE TABLE daily_update_batches(batch_id TEXT PRIMARY KEY, status TEXT NOT NULL);
                CREATE TABLE daily_update_items(batch_id TEXT NOT NULL, code TEXT NOT NULL, target_trade_date TEXT NOT NULL, status TEXT NOT NULL, error_code TEXT NOT NULL DEFAULT '', last_valid_date TEXT NOT NULL DEFAULT '', attempt_count INTEGER NOT NULL DEFAULT 0, updated_at TEXT NOT NULL);
                CREATE TABLE index_daily(code TEXT NOT NULL, trade_date TEXT NOT NULL, batch_id TEXT NOT NULL, receipt_digest TEXT NOT NULL, quality_status TEXT NOT NULL);
                CREATE TABLE source_receipt(batch_id TEXT NOT NULL, response_digest TEXT NOT NULL, status TEXT NOT NULL);
                """
            )
            connection.commit()
        finally:
            connection.close()

    def tearDown(self) -> None:
        snapshot.RUNTIME_DB = self.original_runtime_db
        snapshot._resolve_rollout_state = self.original_rollout
        root = self.root
        self.tempdir.cleanup()
        self.assertFalse(root.exists(), "temporary snapshot fixtures must be removable")

    def _write(self) -> tuple[dict[str, object], bytes, bytes]:
        target = snapshot.write_local_monitoring_status_snapshot(
            self.db, self.root / "status", datetime(2026, 8, 15, 16, tzinfo=timezone.utc)
        )
        envelope = json.loads(target.read_text(encoding="utf-8"))
        payload = base64.b64decode(envelope["payloadBase64"], validate=True)
        vault = json.loads((self.root / "status" / snapshot.KEY_VAULT.name).read_text(encoding="utf-8"))
        key = snapshot._crypt_unprotect(base64.b64decode(vault["protectedKeyBase64"], validate=True))
        return envelope, payload, key

    def test_authorized_route_entries_are_waiting_and_expose_no_market_or_valuation_values(self) -> None:
        envelope, payload, key = self._write()
        body = json.loads(payload.decode("utf-8"))
        route_mapping, route_error = snapshot._load_authorized_ui_ids()
        self.assertEqual(route_error, "")
        self.assertEqual(len(route_mapping), 299)
        self.assertEqual(set(envelope), {"schema", "payloadBase64", "payloadSha256", "hmacSha256"})
        self.assertEqual(envelope["payloadSha256"], hashlib.sha256(payload).hexdigest())
        self.assertEqual(envelope["hmacSha256"], hmac.new(key, payload, hashlib.sha256).hexdigest())
        self.assertEqual({entry["canonicalId"] for entry in body["entries"]}, set(route_mapping.values()))
        self.assertEqual(len(body["entries"]), 299)
        self.assertEqual(body["schema"], "guanlan.desktop-monitoring-status.v3")
        self.assertEqual(body["rollout"], {
            "activeRouteCount": 5,
            "completedCohortCount": 1,
            "nextStage": "mvp20",
            "nextStageRouteCount": 20,
            "nextStageState": "ready",
            "formalState": "disabled",
        })
        self.assertFalse(any("930903" in entry["canonicalId"] for entry in body["entries"]))
        self.assertTrue(all(entry["monitoringState"] == "waiting" for entry in body["entries"]))
        self.assertTrue(all(set(entry) == {"canonicalId", "monitoringState", "reasonCode", "targetTradeDate", "lastValidTradeDate", "retryCount"} for entry in body["entries"]))
        self.assertTrue(all(entry["lastValidTradeDate"] == "" and entry["retryCount"] == 0 for entry in body["entries"]))
        def all_keys(value: object) -> set[str]:
            if isinstance(value, dict):
                return set(value) | set().union(*(all_keys(child) for child in value.values()))
            if isinstance(value, list):
                return set().union(*(all_keys(child) for child in value)) if value else set()
            return set()

        forbidden_keys = {"token", "close", "price", "pe", "pb", "dy", "valuation", "receipt", "path", "url", "source", "provider"}
        self.assertFalse({key.lower() for key in all_keys(body)} & forbidden_keys)

    def test_closed_market_is_restricted_and_only_closed_accepted_batch_is_updated(self) -> None:
        connection = sqlite3.connect(self.db)
        try:
            connection.execute("INSERT INTO daily_update_batches VALUES('closed','restricted')")
            connection.execute("INSERT INTO daily_update_items VALUES(?,?,?,?,?,?,?,?)", ("closed", "000300.CSI", "20260815", "restricted", "market_closed_or_unverified", "20260814", 3, "2026-08-15T16:00:00"))
            connection.execute("INSERT INTO daily_update_batches VALUES('accepted','success')")
            connection.execute("INSERT INTO daily_update_items VALUES(?,?,?,?,?,?,?,?)", ("accepted", "000905.CSI", "20260814", "updated", "", "20260814", 1, "2026-08-15T17:00:00"))
            connection.execute("INSERT INTO index_daily VALUES(?,?,?,?,?)", ("000905.CSI", "20260814", "accepted", "digest-1", "accepted"))
            connection.execute("INSERT INTO source_receipt VALUES(?,?,?)", ("accepted", "digest-1", "accepted"))
            connection.commit()
        finally:
            connection.close()
        _, payload, _ = self._write()
        by_id = {entry["canonicalId"]: entry for entry in json.loads(payload.decode("utf-8"))["entries"]}
        self.assertEqual(by_id["000300"]["monitoringState"], "restricted")
        self.assertEqual(by_id["000905"]["monitoringState"], "updated")
        self.assertEqual(by_id["000905"]["reasonCode"], "updated_monitoring_only")
        self.assertEqual(by_id["000300"]["lastValidTradeDate"], "20260814")
        self.assertEqual(by_id["000300"]["retryCount"], 2)
        self.assertEqual(by_id["000905"]["lastValidTradeDate"], "20260814")
        self.assertEqual(by_id["000905"]["retryCount"], 0)

    def test_late_historical_recovery_never_overrides_newer_trading_day(self) -> None:
        connection = sqlite3.connect(self.db)
        try:
            connection.execute("INSERT INTO daily_update_batches VALUES('today','success')")
            connection.execute("INSERT INTO daily_update_items VALUES(?,?,?,?,?,?,?,?)", ("today", "000300.CSI", "20260815", "updated", "", "20260815", 1, "2026-08-15T16:10:01"))
            connection.execute("INSERT INTO index_daily VALUES(?,?,?,?,?)", ("000300.CSI", "20260815", "today", "digest-today", "accepted"))
            connection.execute("INSERT INTO source_receipt VALUES(?,?,?)", ("today", "digest-today", "accepted"))
            connection.execute("INSERT INTO daily_update_batches VALUES('older-recovery','exception')")
            connection.execute("INSERT INTO daily_update_items VALUES(?,?,?,?,?,?,?,?)", ("older-recovery", "000300.CSI", "20260814", "exception", "duplicate_trade_date", "20260813", 1, "2026-08-15T16:10:02"))
            connection.commit()
        finally:
            connection.close()
        _, payload, _ = self._write()
        by_id = {entry["canonicalId"]: entry for entry in json.loads(payload.decode("utf-8"))["entries"]}
        self.assertEqual("updated", by_id["000300"]["monitoringState"])
        self.assertEqual("20260815", by_id["000300"]["targetTradeDate"])

    def test_invalid_progress_metadata_is_an_exception_without_hiding_other_statuses(self) -> None:
        connection = sqlite3.connect(self.db)
        try:
            connection.execute("INSERT INTO daily_update_batches VALUES('invalid-progress','success')")
            connection.execute(
                "INSERT INTO daily_update_items VALUES(?,?,?,?,?,?,?,?)",
                ("invalid-progress", "000922.CSI", "20990101", "updated", "", "20990102", -1, "2026-08-15T18:00:00"),
            )
            connection.commit()
        finally:
            connection.close()
        _, payload, _ = self._write()
        by_id = {entry["canonicalId"]: entry for entry in json.loads(payload.decode("utf-8"))["entries"]}
        self.assertEqual(by_id["000922"]["monitoringState"], "exception")
        self.assertEqual(by_id["000922"]["reasonCode"], "local_status_unavailable")
        self.assertEqual(by_id["000922"]["targetTradeDate"], "")
        self.assertEqual(by_id["000922"]["lastValidTradeDate"], "")
        self.assertEqual(by_id["000922"]["retryCount"], 0)
        self.assertEqual(by_id["000300"]["monitoringState"], "waiting")

    def test_response_row_validation_reason_is_preserved_as_fixed_restricted_state(self) -> None:
        connection = sqlite3.connect(self.db)
        try:
            connection.execute("INSERT INTO daily_update_batches VALUES('bad-response','restricted')")
            connection.execute(
                "INSERT INTO daily_update_items VALUES(?,?,?,?,?,?,?,?)",
                ("bad-response", "000300.CSI", "20260815", "restricted", "response_rows_unverified", "20260814", 1, "2026-08-15T18:00:00"),
            )
            connection.commit()
        finally:
            connection.close()
        _, payload, _ = self._write()
        by_id = {entry["canonicalId"]: entry for entry in json.loads(payload.decode("utf-8"))["entries"]}
        self.assertEqual(by_id["000300"]["monitoringState"], "restricted")
        self.assertEqual(by_id["000300"]["reasonCode"], "response_rows_unverified")

    def test_empty_provider_response_is_preserved_as_delayed_retry_state(self) -> None:
        connection = sqlite3.connect(self.db)
        try:
            connection.execute("INSERT INTO daily_update_batches VALUES('empty-provider','delayed')")
            connection.execute(
                "INSERT INTO daily_update_items VALUES(?,?,?,?,?,?,?,?)",
                ("empty-provider", "000300.CSI", "20260815", "delayed", "provider_empty_response", "20260814", 5, "2026-08-15T18:00:00"),
            )
            connection.commit()
        finally:
            connection.close()
        _, payload, _ = self._write()
        by_id = {entry["canonicalId"]: entry for entry in json.loads(payload.decode("utf-8"))["entries"]}
        self.assertEqual(by_id["000300"]["monitoringState"], "delayed")
        self.assertEqual(by_id["000300"]["reasonCode"], "provider_empty_response")
        self.assertEqual(by_id["000300"]["lastValidTradeDate"], "20260814")
        self.assertEqual(by_id["000300"]["retryCount"], 4)

    def test_delayed_row_recovers_last_valid_date_only_from_accepted_receipt(self) -> None:
        connection = sqlite3.connect(self.db)
        try:
            connection.execute("INSERT INTO daily_update_batches VALUES('history','success')")
            connection.execute("INSERT INTO index_daily VALUES(?,?,?,?,?)",
                               ("000300.CSI", "20260814", "history", "trusted", "accepted"))
            connection.execute("INSERT INTO source_receipt VALUES(?,?,?)",
                               ("history", "trusted", "accepted"))
            connection.execute("INSERT INTO daily_update_batches VALUES('untrusted','success')")
            connection.execute("INSERT INTO index_daily VALUES(?,?,?,?,?)",
                               ("000300.CSI", "20260815", "untrusted", "rejected", "accepted"))
            connection.execute("INSERT INTO source_receipt VALUES(?,?,?)",
                               ("untrusted", "rejected", "rejected"))
            connection.execute("INSERT INTO daily_update_batches VALUES('empty-current','delayed')")
            connection.execute(
                "INSERT INTO daily_update_items VALUES(?,?,?,?,?,?,?,?)",
                ("empty-current", "000300.CSI", "20260816", "delayed",
                 "provider_empty_response", "", 2, "2026-08-16T18:00:00"),
            )
            connection.commit()
        finally:
            connection.close()
        _, payload, _ = self._write()
        by_id = {entry["canonicalId"]: entry for entry in json.loads(payload.decode("utf-8"))["entries"]}
        self.assertEqual(by_id["000300"]["monitoringState"], "delayed")
        self.assertEqual(by_id["000300"]["targetTradeDate"], "20260816")
        self.assertEqual(by_id["000300"]["lastValidTradeDate"], "20260814")
        self.assertEqual(by_id["000300"]["retryCount"], 1)

    def test_last_valid_fallback_never_crosses_target_trade_date(self) -> None:
        connection = sqlite3.connect(self.db)
        try:
            for batch, day in (("older", "20260814"), ("future", "20260817")):
                connection.execute("INSERT INTO daily_update_batches VALUES(?, 'success')", (batch,))
                connection.execute("INSERT INTO index_daily VALUES(?,?,?,?,?)",
                                   ("000300.CSI", day, batch, batch + "-digest", "accepted"))
                connection.execute("INSERT INTO source_receipt VALUES(?,?,?)",
                                   (batch, batch + "-digest", "accepted"))
            connection.execute("INSERT INTO daily_update_batches VALUES('delayed-target','delayed')")
            connection.execute(
                "INSERT INTO daily_update_items VALUES(?,?,?,?,?,?,?,?)",
                ("delayed-target", "000300.CSI", "20260816", "delayed",
                 "provider_empty_response", "", 1, "2026-08-16T18:00:00"),
            )
            connection.commit()
        finally:
            connection.close()
        _, payload, _ = self._write()
        row = next(entry for entry in json.loads(payload.decode("utf-8"))["entries"]
                   if entry["canonicalId"] == "000300")
        self.assertEqual(row["monitoringState"], "delayed")
        self.assertEqual(row["lastValidTradeDate"], "20260814")

    def test_invalid_authorized_route_mapping_blocks_publication(self) -> None:
        with patch.object(snapshot, "_load_authorized_ui_ids", return_value=({}, "monitoring_route_manifest_invalid")):
            with self.assertRaisesRegex(ValueError, "monitoring_route_manifest_invalid"):
                snapshot.write_local_monitoring_status_snapshot(
                    self.db, self.root / "status", datetime(2026, 8, 15, 16, tzinfo=timezone.utc)
                )

    def test_tampered_payload_invalidates_hmac(self) -> None:
        envelope, payload, key = self._write()
        changed = payload.replace(b"waiting", b"updated", 1)
        self.assertNotEqual(envelope["hmacSha256"], hmac.new(key, changed, hashlib.sha256).hexdigest())

    def test_worker_command_publishes_a_status_snapshot_without_changing_monitoring_result(self) -> None:
        class FakeWorker:
            def run_once(self, *_args, **_kwargs):
                return {"status": "restricted", "success_count": 0, "fail_count": 1, "error_code": "market_closed_or_unverified"}

        with patch.object(worker, "DailyUpdateWorker", return_value=FakeWorker()), patch.object(
            snapshot, "write_local_monitoring_status_snapshot"
        ) as publish:
            self.assertEqual(worker.main(["--once", "--trade-date", "20260815"]), 0)
        publish.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()
