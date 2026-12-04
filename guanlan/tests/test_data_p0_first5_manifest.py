"""Offline contract tests for DATA-P0-FIRST5-011.

These tests use an isolated SQLite database and injected source responses.  They
never access a Tushare token, network, task scheduler, or the runtime database.
"""
from __future__ import annotations

import sqlite3
import tempfile
import unittest
import math
from types import ModuleType
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

PROJECT_ROOT = Path(__file__).resolve().parents[1]
import sys

sys.path.insert(0, str(PROJECT_ROOT))
import guanlan_update_worker as worker


TARGET = "20260814"
NOW = datetime(2026, 8, 14, 16, 0, 0)


def market_open(_: str):
    return True, {"source": "offline_test", "api_name": "trade_cal"}, ""


def accepted_reply(code: str) -> worker.SourceReply:
    route, error = worker._first_five_route(code)
    assert route is not None and not error
    provider = str(route["provider_code"])
    return worker.SourceReply(
        rows=(
            {
                "ts_code": provider,
                "trade_date": TARGET,
                "close": 1234.5,
                "pre_close": 1220.0,
                "pct_chg": 1.19,
                "vol": 100.0,
                "amount": 200.0,
            },
        ),
        receipt={
            "source": "offline_test",
            "source_tier": "test",
            "api_or_file": "fake-index-daily",
            "canonical_code": code,
            "provider_code": provider,
            "variant": "PR",
            "target_trade_date": TARGET,
            "actual_data_date": TARGET,
            "license_status": "offline_test",
            "parser_version": "data-p0-first5-test-v1",
            "requested_fields": ("ts_code", "trade_date", "close"),
            "returned_fields": ("ts_code", "trade_date", "close", "pre_close", "pct_chg", "vol", "amount"),
            "units": {
                "ts_code": "provider_identifier",
                "trade_date": "yyyymmdd",
                "close": "index_points",
                "pre_close": "index_points",
                "pct_chg": "percent",
                "vol": "provider_declared",
                "amount": "provider_declared",
            },
        },
    )


class FirstFiveManifestContractTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tempdir = tempfile.TemporaryDirectory()
        self.original_runtime_db = worker.RUNTIME_DB
        worker.RUNTIME_DB = Path(self.tempdir.name) / "isolated-first5.db"
        with self._connection() as connection:
            worker.ensure_monitor_schema(connection)
            for code in sorted(worker.FIRST_FIVE_CANONICAL_CODES):
                connection.execute(
                    "INSERT INTO index_catalog(code,name,provider,variant,enabled) VALUES(?,?,?,?,1)",
                    (code, code, "legacy", "TR"),
                )
            worker.ensure_monitor_schema(connection)

    def tearDown(self) -> None:
        temporary_root = Path(self.tempdir.name)
        worker.RUNTIME_DB = self.original_runtime_db
        self.tempdir.cleanup()
        self.assertFalse(temporary_root.exists(), "temporary SQLite directory must be removable on Windows")

    @contextmanager
    def _connection(self):
        """Unlike sqlite3.Connection.__exit__, explicitly close the Windows file handle."""
        connection = worker.runtime_connection(worker.RUNTIME_DB)
        try:
            yield connection
        finally:
            connection.close()

    def _worker(self, source=accepted_reply, calendar=market_open) -> worker.DailyUpdateWorker:
        return worker.DailyUpdateWorker(
            db_path=worker.RUNTIME_DB,
            price_source=source,
            market_open=calendar,
            clock=lambda: NOW,
        )

    def test_manifest_covers_exact_first_five_and_disables_formal_valuation(self) -> None:
        routes, rejected, error = worker._load_first_five_route_manifest()
        self.assertEqual(error, "")
        self.assertEqual(set(routes), worker.FIRST_FIVE_CANONICAL_CODES)
        self.assertEqual(rejected, worker.HARD_REJECT_930903_NORMALIZED_VARIANTS)
        for code, route in routes.items():
            self.assertEqual(route["canonical_code"], code)
            self.assertEqual(route["variant"], "PR")
            self.assertFalse(route["formal_valuation"]["enabled"])
            contract = route["source_contract"]
            self.assertEqual(contract["source"], "Tushare")
            self.assertEqual(contract["source_tier"], "tushare")
            self.assertEqual(contract["api_or_file"], "index_daily")
            self.assertEqual(contract["production_license_status"], "unverified")
            self.assertEqual(contract["test_license_status"], "offline_test")
        with self._connection() as connection:
            rows = connection.execute(
                "SELECT code,provider,variant,formal_valuation_enabled,formal_valuation_reason "
                "FROM index_catalog WHERE code IN ({})".format(
                    ",".join("?" for _ in worker.FIRST_FIVE_CANONICAL_CODES)
                ),
                tuple(sorted(worker.FIRST_FIVE_CANONICAL_CODES)),
            ).fetchall()
        self.assertEqual(len(rows), 5)
        for row in rows:
            self.assertEqual(row["variant"], "PR")
            self.assertEqual(row["formal_valuation_enabled"], 0)
            self.assertIn("pending", row["formal_valuation_reason"])

    def test_default_scheduled_selection_is_bounded_to_first_five_routes(self) -> None:
        calls: list[str] = []

        def source(code: str) -> worker.SourceReply:
            calls.append(code)
            return accepted_reply(code)

        with self._connection() as connection:
            connection.execute(
                "INSERT INTO index_catalog(code,name,provider,variant,enabled) VALUES(?,?,?,?,1)",
                ("000001.SH", "unlicensed-directory-entry", "legacy", "PR"),
            )

        result = self._worker(source).run_once(TARGET, codes=None, mode="test")

        self.assertEqual(result["status"], "success")
        self.assertEqual(result["success_count"], 5)
        self.assertEqual(calls, sorted(worker.FIRST_FIVE_CANONICAL_CODES))
        with self._connection() as connection:
            rows = connection.execute("SELECT code FROM index_daily ORDER BY code").fetchall()
        self.assertEqual([row[0] for row in rows], sorted(worker.FIRST_FIVE_CANONICAL_CODES))

    def test_legacy_update_runs_is_preserved_and_migrated_to_current_batch_ledger(self) -> None:
        """A real installation has retained run rows from the retired workflow.

        The first current monitoring batch must add its own nullable batch-key
        columns without rewriting the legacy row, then close its new row with
        the current batch identity.
        """
        with self._connection() as connection:
            connection.execute("DROP INDEX IF EXISTS idx_update_runs_monitoring_batch")
            connection.execute("DROP TABLE update_runs")
            connection.execute(
                """CREATE TABLE update_runs(
                       id INTEGER PRIMARY KEY AUTOINCREMENT,
                       started_at TEXT NOT NULL, ended_at TEXT, status TEXT NOT NULL,
                       success_count INTEGER NOT NULL, fail_count INTEGER NOT NULL,
                       retry_count INTEGER NOT NULL, message TEXT NOT NULL)"""
            )
            connection.execute(
                """INSERT INTO update_runs(started_at,ended_at,status,success_count,fail_count,retry_count,message)
                   VALUES('2026-08-14T16:00:00Z','2026-08-14T16:01:00Z','success',5,0,0,'retained_legacy')"""
            )

        result = self._worker().run_once(TARGET, ["000300.CSI"], mode="test")
        self.assertEqual(result["status"], "success")
        with self._connection() as connection:
            columns = {row[1] for row in connection.execute("PRAGMA table_info(update_runs)")}
            rows = connection.execute(
                """SELECT batch_id,target_trade_date,status,success_count,fail_count,
                          retry_count,error_code,mode,message
                   FROM update_runs ORDER BY id"""
            ).fetchall()
        self.assertTrue({"batch_id", "target_trade_date", "error_code", "mode"} <= columns)
        self.assertEqual(len(rows), 2)
        self.assertEqual(
            tuple(rows[0]),
            (None, None, "success", 5, 0, 0, "", "", "retained_legacy"),
        )
        self.assertEqual(
            tuple(rows[1]),
            (result["batch_id"], TARGET, "success", 1, 0, 0, "", "test", ""),
        )

    def test_cli_without_flags_uses_bounded_retry_cycle(self) -> None:
        """The installed scheduled-task command has no flags and must never degrade to a one-shot run."""
        calls: list[object] = []

        class FakeWorker:
            def run_retry_cycle(self, target_trade_date=None):
                calls.append(("retry", target_trade_date))
                return {"status": "success", "success_count": 5, "fail_count": 0}

            def run_once(self, *args, **kwargs):
                calls.append(("once", args, kwargs))
                raise AssertionError("the no-flag scheduled entry must use run_retry_cycle")

        snapshot_module = ModuleType("desktop_monitoring_snapshot")
        snapshot_module.write_local_monitoring_status_snapshot = lambda: calls.append(("snapshot",))
        with patch.object(worker, "DailyUpdateWorker", return_value=FakeWorker()), patch.dict(
            sys.modules,
            {"desktop_monitoring_snapshot": snapshot_module},
        ):
            exit_code = worker.main([])

        self.assertEqual(exit_code, 0)
        self.assertEqual(calls, [("retry", None), ("snapshot",)])

    def test_scheduled_retry_continues_other_routes_then_retries_only_delayed_route(self) -> None:
        calls: list[str] = []
        sleeps: list[float] = []

        def source(code: str) -> worker.SourceReply:
            calls.append(code)
            if code == "000300.CSI" and calls.count(code) == 1:
                return worker.SourceReply((), {}, "network_or_parse_error")
            return accepted_reply(code)

        def issued_permit(code: str, _: datetime) -> worker._TusharePreflightPermit:
            route, error = worker._first_five_route(code)
            self.assertEqual(error, "")
            self.assertIsNotNone(route)
            return worker._TusharePreflightPermit(
                canonical_code=code,
                provider_code=str(route["provider_code"]),
                evidence_id="offline-retry-test",
                _capability=worker._TUSHARE_PREFLIGHT_CAPABILITY,
            )

        with patch.object(worker, "_issue_tushare_preflight_permit", side_effect=issued_permit):
            result = self._worker(source).run_retry_cycle(TARGET, sleep=sleeps.append)

        self.assertEqual(result["status"], "success")
        self.assertEqual(sleeps, [5 * 60])
        self.assertEqual(calls.count("000300.CSI"), 2)
        self.assertEqual(set(calls), worker.FIRST_FIVE_CANONICAL_CODES)
        with self._connection() as connection:
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM index_daily").fetchone()[0], 5)
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM source_receipt WHERE status='accepted'").fetchone()[0], 5)
            valuation_table_exists = connection.execute(
                "SELECT COUNT(*) FROM sqlite_master WHERE type='table' AND name='valuation_daily'"
            ).fetchone()[0]
            batches = connection.execute(
                "SELECT status,success_count,fail_count FROM daily_update_batches ORDER BY started_at"
            ).fetchall()
            runs = connection.execute(
                "SELECT status,success_count,fail_count,retry_count,error_code,mode FROM update_runs ORDER BY started_at"
            ).fetchall()
        self.assertEqual(valuation_table_exists, 0)
        self.assertEqual([tuple(row) for row in batches], [("delayed", 4, 1), ("success", 1, 0)])
        self.assertEqual(
            [tuple(row) for row in runs],
            [("delayed", 4, 1, 0, "network_or_parse_error", "scheduled"), ("success", 1, 0, 1, "", "scheduled")],
        )

    def test_scheduled_retry_exhausts_the_five_configured_backoff_points(self) -> None:
        calls: list[str] = []
        sleeps: list[float] = []

        def delayed_source(code: str) -> worker.SourceReply:
            calls.append(code)
            return worker.SourceReply((), {}, "network_or_parse_error")

        def issued_permit(code: str, _: datetime) -> worker._TusharePreflightPermit:
            route, error = worker._first_five_route(code)
            self.assertEqual(error, "")
            self.assertIsNotNone(route)
            return worker._TusharePreflightPermit(
                canonical_code=code,
                provider_code=str(route["provider_code"]),
                evidence_id="offline-retry-test",
                _capability=worker._TUSHARE_PREFLIGHT_CAPABILITY,
            )

        with patch.object(worker, "_issue_tushare_preflight_permit", side_effect=issued_permit):
            result = self._worker(delayed_source).run_retry_cycle(TARGET, sleep=sleeps.append)

        self.assertEqual(result["status"], "delayed")
        self.assertEqual(result["error_code"], "network_or_parse_error")
        self.assertEqual(sleeps, [5 * 60, 10 * 60, 15 * 60, 30 * 60])
        self.assertEqual(len(calls), len(worker.FIRST_FIVE_CANONICAL_CODES) * len(worker.RETRY_MINUTES))
        self.assertEqual(set(calls), worker.FIRST_FIVE_CANONICAL_CODES)
        with self._connection() as connection:
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM index_daily").fetchone()[0], 0)
            valuation_table_exists = connection.execute(
                "SELECT COUNT(*) FROM sqlite_master WHERE type='table' AND name='valuation_daily'"
            ).fetchone()[0]
            batches = connection.execute("SELECT status,success_count,fail_count FROM daily_update_batches").fetchall()
        self.assertEqual(valuation_table_exists, 0)
        self.assertEqual(len(batches), len(worker.RETRY_MINUTES))
        self.assertTrue(all(tuple(row) == ("delayed", 0, 5) for row in batches))

    def test_all_five_routes_accept_only_fake_pr_receipts_without_valuation_write(self) -> None:
        result = self._worker().run_once(TARGET, sorted(worker.FIRST_FIVE_CANONICAL_CODES), mode="test")
        self.assertEqual(result["status"], "success")
        self.assertEqual(result["success_count"], 5)
        with self._connection() as connection:
            daily = connection.execute(
                "SELECT code,canonical_code,provider_code,variant,receipt_digest,batch_id,quality_status "
                "FROM index_daily ORDER BY code"
            ).fetchall()
            receipts = connection.execute(
                "SELECT code,source,source_tier,api_or_file,license_status,response_digest,batch_id,status "
                "FROM source_receipt WHERE status='accepted' ORDER BY code"
            ).fetchall()
            valuation_tables = connection.execute(
                "SELECT COUNT(*) FROM sqlite_master WHERE type='table' AND name='valuation_daily'"
            ).fetchone()[0]
        self.assertEqual(len(daily), 5)
        self.assertEqual(len(receipts), 5)
        self.assertEqual(valuation_tables, 0)
        for row in daily:
            self.assertEqual(row["code"], row["canonical_code"])
            self.assertEqual(row["variant"], "PR")
            self.assertTrue(row["receipt_digest"])
            self.assertTrue(row["batch_id"])
            self.assertEqual(row["quality_status"], "accepted")
        for row in receipts:
            self.assertEqual(row["source"], "Tushare")
            self.assertEqual(row["source_tier"], "tushare")
            self.assertEqual(row["api_or_file"], "index_daily")
            self.assertEqual(row["license_status"], "offline_test")
            self.assertEqual(row["status"], "accepted")

        with self._connection() as connection:
            chains = connection.execute(
                """SELECT d.code,d.receipt_digest AS daily_receipt_digest,d.batch_id AS daily_batch_id,
                          r.response_digest AS receipt_digest,r.batch_id AS receipt_batch_id,
                          i.receipt_digest AS item_receipt_digest,i.status AS item_status,b.status AS batch_status
                   FROM index_daily d
                   JOIN source_receipt r ON r.response_digest=d.receipt_digest
                   JOIN daily_update_items i ON i.batch_id=d.batch_id AND i.code=d.code
                   JOIN daily_update_batches b ON b.batch_id=d.batch_id"""
            ).fetchall()
        self.assertEqual(len(chains), 5)
        for chain in chains:
            self.assertEqual(chain["daily_receipt_digest"], chain["receipt_digest"])
            self.assertEqual(chain["daily_receipt_digest"], chain["item_receipt_digest"])
            self.assertEqual(chain["daily_batch_id"], chain["receipt_batch_id"])
            self.assertEqual(chain["item_status"], "updated")
            self.assertEqual(chain["batch_status"], "success")

        with self._connection() as connection:
            run = connection.execute(
                """SELECT batch_id,target_trade_date,status,success_count,fail_count,
                          retry_count,error_code,mode,started_at,ended_at
                   FROM update_runs WHERE batch_id=?""",
                (result["batch_id"],),
            ).fetchone()
        self.assertIsNotNone(run)
        self.assertEqual(run["batch_id"], result["batch_id"])
        self.assertEqual(run["target_trade_date"], TARGET)
        self.assertEqual(run["status"], "success")
        self.assertEqual((run["success_count"], run["fail_count"], run["retry_count"]), (5, 0, 0))
        self.assertEqual((run["error_code"], run["mode"]), ("", "test"))
        self.assertTrue(run["started_at"])
        self.assertTrue(run["ended_at"])

    def test_930903_common_variants_are_rejected_before_source_or_calendar(self) -> None:
        calls = {"source": 0, "calendar": 0}

        def forbidden_source(_: str) -> worker.SourceReply:
            calls["source"] += 1
            raise AssertionError("source must not run")

        def forbidden_calendar(_: str):
            calls["calendar"] += 1
            raise AssertionError("calendar must not run")

        with patch.object(worker, "_load_first_five_route_manifest", side_effect=AssertionError("manifest must not load")):
            for code in ("930903", "930903.CSI", "930903.SH", "930903.SZ", "930903.CN", "CSI930903"):
                result = self._worker(forbidden_source, forbidden_calendar).run_once(TARGET, [code], mode="test")
                self.assertEqual(result["status"], "restricted")
                self.assertEqual(result["error_code"], "hard_rejected_930903_variant")
        self.assertEqual(calls, {"source": 0, "calendar": 0})
        with self._connection() as connection:
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM index_daily").fetchone()[0], 0)

    def test_catalogue_930903_cannot_expand_the_fixed_first_five_update_scope(self) -> None:
        with self._connection() as connection:
            connection.execute("INSERT INTO index_catalog(code,name,enabled) VALUES('930903.SH','forbidden',1)")

        source_calls: list[str] = []

        def fixed_scope_source(code: str) -> worker.SourceReply:
            self.assertNotIn(worker._normalized_code_variant(code), worker.HARD_REJECT_930903_NORMALIZED_VARIANTS)
            source_calls.append(code)
            return accepted_reply(code)

        result = self._worker(fixed_scope_source).run_once(TARGET, codes=None, mode="test")
        self.assertEqual(result["status"], "success")
        self.assertEqual(set(source_calls), worker.FIRST_FIVE_CANONICAL_CODES)
        with self._connection() as connection:
            self.assertEqual(
                connection.execute("SELECT COUNT(*) FROM index_daily WHERE code='930903.SH'").fetchone()[0],
                0,
            )

    def test_reply_metadata_cannot_promote_or_override_manifest_contract(self) -> None:
        def forged_reply(code: str) -> worker.SourceReply:
            reply = accepted_reply(code)
            forged = dict(reply.receipt)
            forged.update(
                {
                    "source": "forged-official",
                    "source_tier": "official",
                    "api_or_file": "forged-api",
                    "license_status": "official_verified",
                    "parser_version": "forged-parser",
                    "units": {"close": "forged"},
                }
            )
            return worker.SourceReply(reply.rows, forged)

        result = self._worker(forged_reply).run_once(TARGET, ["000300.CSI"], mode="test")
        self.assertEqual(result["status"], "success")
        with self._connection() as connection:
            receipt = connection.execute(
                "SELECT source,source_tier,api_or_file,license_status,parser_version,units "
                "FROM source_receipt WHERE status='accepted'"
            ).fetchone()
        self.assertEqual(receipt["source"], "Tushare")
        self.assertEqual(receipt["source_tier"], "tushare")
        self.assertEqual(receipt["api_or_file"], "index_daily")
        self.assertEqual(receipt["license_status"], "offline_test")
        self.assertEqual(receipt["parser_version"], "tushare-index-daily-v1")
        self.assertIn("index_points", receipt["units"])

    def test_production_mode_remains_restricted_when_manifest_license_is_unverified(self) -> None:
        result = self._worker(accepted_reply).run_once(TARGET, ["000300.CSI"], mode="manual")
        self.assertEqual(result["status"], "restricted")
        self.assertEqual(result["error_code"], "license_unverified")
        with self._connection() as connection:
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM index_daily").fetchone()[0], 0)
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM source_receipt WHERE status='accepted'").fetchone()[0], 0)
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM daily_update_batches WHERE status='running'").fetchone()[0], 0)

    def test_bare_tushare_adapter_requires_license_preflight_before_environment_or_network(self) -> None:
        # 012C strengthens the old token-missing contract: a direct adapter
        # invocation must close before it can inspect a token or construct I/O.
        def forbidden_credential(*_args, **_kwargs):
            raise AssertionError("bare adapter must not read a local credential")

        def forbidden_open(*_args, **_kwargs):
            raise AssertionError("bare adapter must not open a network request")

        with patch.object(worker, "load_tushare_token", side_effect=forbidden_credential), patch.object(
            worker, "_open_tushare_request", side_effect=forbidden_open
        ):
            reply = worker.tushare_price_source("000300.CSI")
        self.assertEqual(reply.error_code, "license_preflight_required")
        self.assertEqual(reply.rows, ())

    def test_last_valid_requires_identity_pr_accepted_positive_and_receipt_digest(self) -> None:
        self.assertEqual(self._worker().run_once(TARGET, ["000300.CSI"], mode="test")["status"], "success")
        with self._connection() as connection:
            checker = self._worker()
            self.assertEqual(checker._last_valid_date(connection, "000300.CSI", TARGET), TARGET)
            connection.execute("UPDATE index_daily SET variant='TR' WHERE code='000300.CSI'")
            self.assertEqual(checker._last_valid_date(connection, "000300.CSI", TARGET), "")
            connection.execute("UPDATE index_daily SET variant='PR', provider_code='wrong.provider' WHERE code='000300.CSI'")
            self.assertEqual(checker._last_valid_date(connection, "000300.CSI", TARGET), "")
            connection.execute("UPDATE index_daily SET provider_code='000300.SH', close=-1 WHERE code='000300.CSI'")
            self.assertEqual(checker._last_valid_date(connection, "000300.CSI", TARGET), "")
            connection.execute("UPDATE index_daily SET close=1234.5, receipt_digest='not-a-receipt' WHERE code='000300.CSI'")
            self.assertEqual(checker._last_valid_date(connection, "000300.CSI", TARGET), "")
            connection.execute(
                "UPDATE index_daily SET receipt_digest=(SELECT response_digest FROM source_receipt "
                "WHERE code='000300.CSI' AND status='accepted' LIMIT 1) WHERE code='000300.CSI'"
            )
            connection.execute("UPDATE source_receipt SET status='blocked' WHERE code='000300.CSI'")
            self.assertEqual(checker._last_valid_date(connection, "000300.CSI", TARGET), "")

    def test_explicit_historical_backfill_is_audited_and_default_manual_stays_blocked(self) -> None:
        historical_target = "20260813"
        calls: list[str] = []
        permit_calls: list[str] = []

        def historical_reply(code: str) -> worker.SourceReply:
            calls.append(code)
            reply = accepted_reply(code)
            row = dict(reply.rows[0])
            row["trade_date"] = historical_target
            receipt = dict(reply.receipt)
            receipt["target_trade_date"] = historical_target
            receipt["actual_data_date"] = historical_target
            return worker.SourceReply((row,), receipt)

        def issued_permit(code: str, _: datetime) -> worker._TusharePreflightPermit:
            """Model the already-approved local evidence gate without touching credentials/network."""
            permit_calls.append(code)
            route, error = worker._first_five_route(code)
            self.assertEqual(error, "")
            self.assertIsNotNone(route)
            return worker._TusharePreflightPermit(
                canonical_code=code,
                provider_code=str(route["provider_code"]),
                evidence_id="offline-backfill-test",
                _capability=worker._TUSHARE_PREFLIGHT_CAPABILITY,
            )

        candidate = self._worker(historical_reply)
        blocked = candidate.run_once(historical_target, ["000300.CSI"], mode="manual")
        self.assertEqual(blocked["status"], "blocked")
        self.assertEqual(blocked["error_code"], "historical_target_requires_dry_run")
        self.assertEqual(calls, [])

        with patch.object(worker, "_issue_tushare_preflight_permit", side_effect=issued_permit):
            result = candidate.run_once(
                historical_target,
                ["000300.CSI"],
                mode=worker.MANUAL_BACKFILL_MODE,
                retry_delay_minutes=None,
            )
        self.assertEqual(result["status"], "success")
        self.assertEqual(calls, ["000300.CSI"])
        self.assertEqual(permit_calls, ["000300.CSI", "000300.CSI"])
        with self._connection() as connection:
            batch = dict(
                connection.execute(
                    "SELECT target_trade_date,mode,status,success_count,fail_count FROM daily_update_batches WHERE batch_id=?",
                    (result["batch_id"],),
                ).fetchone()
            )
            daily_count = connection.execute(
                "SELECT COUNT(*) FROM index_daily WHERE code='000300.CSI' AND trade_date=?",
                (historical_target,),
            ).fetchone()[0]
            valuation_table_exists = connection.execute(
                "SELECT COUNT(*) FROM sqlite_master WHERE type='table' AND name='valuation_daily'"
            ).fetchone()[0]
            valuation_count = 0
            if valuation_table_exists:
                valuation_count = connection.execute("SELECT COUNT(*) FROM valuation_daily").fetchone()[0]
        self.assertEqual(batch, {
            "target_trade_date": historical_target,
            "mode": worker.MANUAL_BACKFILL_MODE,
            "status": "success",
            "success_count": 1,
            "fail_count": 0,
        })
        self.assertEqual(daily_count, 1)
        self.assertEqual(valuation_count, 0)

    def test_explicit_historical_backfill_rejects_today_and_future_dates(self) -> None:
        candidate = self._worker()
        for target in (TARGET, "20260815"):
            result = candidate.run_once(target, ["000300.CSI"], mode=worker.MANUAL_BACKFILL_MODE)
            self.assertEqual(result["status"], "blocked")
            self.assertEqual(result["error_code"], "backfill_target_must_be_historical")

    def test_cross_batch_same_trade_date_is_fail_closed_without_overwrite(self) -> None:
        first = self._worker().run_once(TARGET, ["000300.CSI"], mode="test")
        self.assertEqual(first["status"], "success")
        with self._connection() as connection:
            before_daily = dict(
                connection.execute(
                    "SELECT close,prev_close,pct_chg,volume,amount,canonical_code,provider_code,variant,receipt_digest,batch_id "
                    "FROM index_daily WHERE code='000300.CSI' AND trade_date=?",
                    (TARGET,),
                ).fetchone()
            )
            before_receipt = dict(
                connection.execute(
                    "SELECT response_digest,batch_id,status FROM source_receipt WHERE response_digest=?",
                    (before_daily["receipt_digest"],),
                ).fetchone()
            )

        source_calls: list[str] = []

        def changed_reply(code: str) -> worker.SourceReply:
            source_calls.append(code)
            reply = accepted_reply(code)
            changed = dict(reply.rows[0])
            changed.update({"close": 9999.0, "pre_close": 8888.0, "pct_chg": 12.5, "vol": 777.0, "amount": 666.0})
            return worker.SourceReply((changed,), reply.receipt)

        rerun = self._worker(changed_reply).run_once(TARGET, ["000300.CSI", "000905.CSI"], mode="test")
        self.assertEqual(rerun["status"], "exception")
        self.assertEqual(rerun["error_code"], "duplicate_trade_date")
        self.assertNotEqual(rerun["batch_id"], first["batch_id"])
        self.assertEqual(source_calls, ["000300.CSI"], "duplicate evidence must STOP the batch before the next code")
        with self._connection() as connection:
            after_daily = dict(
                connection.execute(
                    "SELECT close,prev_close,pct_chg,volume,amount,canonical_code,provider_code,variant,receipt_digest,batch_id "
                    "FROM index_daily WHERE code='000300.CSI' AND trade_date=?",
                    (TARGET,),
                ).fetchone()
            )
            accepted_count = connection.execute(
                "SELECT COUNT(*) FROM source_receipt WHERE code='000300.CSI' AND status='accepted'"
            ).fetchone()[0]
            original_receipt = dict(
                connection.execute(
                    "SELECT response_digest,batch_id,status FROM source_receipt WHERE response_digest=?",
                    (before_daily["receipt_digest"],),
                ).fetchone()
            )
            rerun_accepted = connection.execute(
                "SELECT COUNT(*) FROM source_receipt WHERE batch_id=? AND status='accepted'",
                (rerun["batch_id"],),
            ).fetchone()[0]
            rerun_batch = connection.execute(
                "SELECT status FROM daily_update_batches WHERE batch_id=?",
                (rerun["batch_id"],),
            ).fetchone()[0]
            rerun_item = dict(
                connection.execute(
                    "SELECT status,error_code,next_retry_at,last_valid_date,receipt_digest "
                    "FROM daily_update_items WHERE batch_id=? AND code='000300.CSI'",
                    (rerun["batch_id"],),
                ).fetchone()
            )
            rerun_run = dict(
                connection.execute(
                    """SELECT batch_id,status,success_count,fail_count,retry_count,error_code,mode,ended_at
                       FROM update_runs WHERE batch_id=?""",
                    (rerun["batch_id"],),
                ).fetchone()
            )
            next_code_daily_count = connection.execute(
                "SELECT COUNT(*) FROM index_daily WHERE code='000905.CSI' AND trade_date=?",
                (TARGET,),
            ).fetchone()[0]
            next_code_item_count = connection.execute(
                "SELECT COUNT(*) FROM daily_update_items WHERE batch_id=? AND code='000905.CSI'",
                (rerun["batch_id"],),
            ).fetchone()[0]
        self.assertEqual(after_daily, before_daily)
        self.assertEqual(original_receipt, before_receipt)
        self.assertEqual(accepted_count, 1)
        self.assertEqual(rerun_accepted, 0)
        self.assertEqual(rerun_batch, "exception")
        self.assertEqual(rerun_item["status"], "exception")
        self.assertEqual(rerun_item["error_code"], "duplicate_trade_date")
        self.assertIsNone(rerun_item["next_retry_at"])
        self.assertEqual(rerun_item["last_valid_date"], TARGET)
        self.assertNotEqual(rerun_item["receipt_digest"], before_daily["receipt_digest"])
        self.assertEqual(rerun_run["batch_id"], rerun["batch_id"])
        self.assertEqual(
            (rerun_run["status"], rerun_run["success_count"], rerun_run["fail_count"], rerun_run["retry_count"]),
            ("exception", 0, 1, 0),
        )
        self.assertEqual((rerun_run["error_code"], rerun_run["mode"]), ("duplicate_trade_date", "test"))
        self.assertTrue(rerun_run["ended_at"])
        self.assertEqual(next_code_daily_count, 0)
        self.assertEqual(next_code_item_count, 0)

    def test_each_supplied_nonfinite_or_impossible_numeric_rejects_and_stops_batch(self) -> None:
        invalid_values = {
            "close": math.nan,
            "pre_close": math.inf,
            "pct_chg": -math.inf,
            "vol": -1,
            "amount": math.nan,
        }
        for field, invalid in invalid_values.items():
            calls: list[str] = []

            def source(code: str, field=field, invalid=invalid) -> worker.SourceReply:
                calls.append(code)
                reply = accepted_reply(code)
                row = dict(reply.rows[0])
                row[field] = invalid
                return worker.SourceReply((row,), reply.receipt)

            result = self._worker(source).run_once(TARGET, ["000300.CSI", "000905.CSI"], mode="test")
            self.assertEqual(result["error_code"], "numeric_value_invalid")
            self.assertEqual(calls, ["000300.CSI"])
            with self._connection() as connection:
                self.assertEqual(connection.execute("SELECT COUNT(*) FROM index_daily").fetchone()[0], 0)
                self.assertEqual(connection.execute("SELECT COUNT(*) FROM source_receipt WHERE status='accepted'").fetchone()[0], 0)
                self.assertEqual(connection.execute("SELECT COUNT(*) FROM daily_update_batches WHERE status='running'").fetchone()[0], 0)

    def test_mismatched_close_previous_close_and_percent_rejects_before_acceptance(self) -> None:
        """A row cannot claim an unrelated daily return for its own closes."""
        def source(code: str) -> worker.SourceReply:
            reply = accepted_reply(code)
            row = dict(reply.rows[0])
            row["pct_chg"] = 0.0
            return worker.SourceReply((row,), reply.receipt)

        result = self._worker(source).run_once(TARGET, ["000300.CSI", "000905.CSI"], mode="test")
        self.assertEqual(result["error_code"], "numeric_value_invalid")
        with self._connection() as connection:
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM index_daily").fetchone()[0], 0)
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM source_receipt WHERE status='accepted'").fetchone()[0], 0)
            item = connection.execute("SELECT status,error_code FROM daily_update_items WHERE code='000300.CSI'").fetchone()
            self.assertEqual(tuple(item), ("exception", "numeric_value_invalid"))

    def test_optional_price_fields_may_be_null_without_weakening_numeric_validation(self) -> None:
        """A provider-declared null is distinct from an invalid supplied value.

        ``close`` stays mandatory.  The other four fields are retained as
        explicit nulls in the receipt digest and local row, matching the
        existing ``_numeric_row_error`` / ``_valid_row`` optional-field
        contract.  This protects index routes whose provider has no reported
        turnover or comparison value for an otherwise valid close.
        """
        def source(code: str) -> worker.SourceReply:
            reply = accepted_reply(code)
            row = dict(reply.rows[0])
            for field in ("pre_close", "pct_chg", "vol", "amount"):
                row[field] = None
            return worker.SourceReply((row,), reply.receipt)

        result = self._worker(source).run_once(TARGET, ["000300.CSI"], mode="test")
        self.assertEqual(result["status"], "success")
        self.assertEqual(result["success_count"], 1)
        with self._connection() as connection:
            persisted = connection.execute(
                "SELECT prev_close,pct_chg,volume,amount FROM index_daily "
                "WHERE code='000300.CSI' AND trade_date=?",
                (TARGET,),
            ).fetchone()
            self.assertEqual(tuple(persisted), (None, None, None, None))
    def test_accepted_transaction_failure_rolls_back_receipt_price_item_and_closes_batch(self) -> None:
        candidate = self._worker()
        original_item = candidate._item

        def fail_accepted_item(connection, batch_id, code, target, status, *args):
            if status == "updated":
                raise sqlite3.OperationalError("simulated item failure")
            return original_item(connection, batch_id, code, target, status, *args)

        with patch.object(candidate, "_item", side_effect=fail_accepted_item):
            result = candidate.run_once(TARGET, ["000300.CSI"], mode="test")
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(result["error_code"], "index_transaction_failed")
        with self._connection() as connection:
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM index_daily").fetchone()[0], 0)
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM source_receipt WHERE status='accepted'").fetchone()[0], 0)
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM daily_update_batches WHERE status='running'").fetchone()[0], 0)


if __name__ == "__main__":
    unittest.main()
