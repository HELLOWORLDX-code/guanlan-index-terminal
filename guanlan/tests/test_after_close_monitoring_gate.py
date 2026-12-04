"""Offline tests for the after-close, monitoring-only scheduler entry point."""
from __future__ import annotations

import sys
import sqlite3
import tempfile
import unittest
from contextlib import ExitStack
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools import run_authorized_after_close_monitoring as after_close


class AfterCloseMonitoringGateTests(unittest.TestCase):
    def setUp(self) -> None:
        # These are orchestration tests, not a request to export real desktop
        # caches or rebuild the user's database. Keep all I/O phases isolated
        # even when a fake worker reports a successful production-shaped run.
        self.io_patches = ExitStack()
        self.addCleanup(self.io_patches.close)
        self.io_mocks = {}
        for name in (
            "publish_desktop_monitoring_market",
            "publish_desktop_retained_history",
            "publish_desktop_research_evidence",
            "publish_desktop_runtime_metric_coverage",
            "publish_desktop_runtime_metric_observations",
            "publish_desktop_retained_metric_observations",
            "recover_one_automatic_backfill",
            "collect_admitted_basic_metrics",
            "refresh_completed_metric_sources",
        ):
            self.io_mocks[name] = self.io_patches.enter_context(patch.object(
                after_close, name, side_effect=lambda outcome, *args, **kwargs: outcome))
        self.io_mocks["metric_gap"] = self.io_patches.enter_context(patch(
            "tools.recover_basic_metric_gap.recover",
            side_effect=lambda outcome, *args, **kwargs: outcome))
        self.io_mocks["daily_materialization"] = self.io_patches.enter_context(patch(
            "daily_valuation.sync.refresh_after_sync",
            return_value={"status": "materialized", "indices": []}))
        # Coverage queries are tested separately against synthetic SQLite
        # files below. Never infer a path to the live database from FakeWorker.
        for name in ("verify_current_scheduled_chain", "existing_complete_current_batch", "current_scope_coverage"):
            self.io_patches.enter_context(patch.object(after_close, name, return_value=None))
        self._resolve = after_close.resolve
        self._worker = after_close.DailyUpdateWorker
        self._publisher = after_close.publish_desktop_monitoring_status
        self._runtime_connection = after_close.worker_module.runtime_connection
        self.resolve_calls = 0
        self.worker_calls: list[dict[str, object]] = []

        def forbidden_resolve() -> dict[str, object]:
            self.resolve_calls += 1
            raise AssertionError("the schedule resolver must not run outside the after-close window")

        after_close.resolve = forbidden_resolve

    def tearDown(self) -> None:
        after_close.resolve = self._resolve
        after_close.DailyUpdateWorker = self._worker
        after_close.publish_desktop_monitoring_status = self._publisher
        after_close.worker_module.runtime_connection = self._runtime_connection

    def test_weekend_is_restricted_before_schedule_or_worker_access(self) -> None:
        result = after_close.execute(datetime(2026, 8, 16, 9, 0, tzinfo=timezone.utc))
        self.assertEqual(result["status"], "restricted")
        self.assertEqual(result["error_code"], "non_business_day_local")
        self.assertEqual(result["active_route_count"], 0)
        self.assertEqual(self.resolve_calls, 0)

    def test_weekday_before_close_is_restricted_before_schedule_or_worker_access(self) -> None:
        # 15:30 China Standard Time on Monday.
        result = after_close.execute(datetime(2026, 8, 17, 7, 30, tzinfo=timezone.utc))
        self.assertEqual(result["status"], "restricted")
        self.assertEqual(result["error_code"], "before_after_close_window")
        self.assertEqual(result["active_route_count"], 0)
        self.assertEqual(self.resolve_calls, 0)

    def test_after_close_passes_only_the_locally_audited_scope_to_worker(self) -> None:
        def ready_resolve() -> dict[str, object]:
            self.resolve_calls += 1
            return {
                "status": "ready",
                "active_codes": ["000300.CSI", "000905.CSI"],
                "completed_cohorts": ["first5"],
            }

        class FakeWorker:
            def run_retry_cycle(_self, *, codes: list[str], mode: str) -> dict[str, object]:
                self.worker_calls.append({"codes": codes, "mode": mode})
                return {"status": "success", "success_count": len(codes), "fail_count": 0}

        after_close.resolve = ready_resolve
        after_close.DailyUpdateWorker = FakeWorker
        after_close.publish_desktop_monitoring_status = lambda outcome: {
            **outcome,
            "desktop_status_snapshot": "written",
        }
        # 16:00 China Standard Time on Monday.
        result = after_close.execute(datetime(2026, 8, 17, 8, 0, tzinfo=timezone.utc))
        self.assertEqual(self.resolve_calls, 1)
        self.assertEqual(self.worker_calls, [{"codes": ["000300.CSI", "000905.CSI"], "mode": "scheduled"}])
        self.assertEqual(result["status"], "success")
        self.assertTrue(result["monitoring_only"])
        self.assertEqual(result["formal_valuation"], "disabled")
        self.assertEqual(result["active_route_count"], 2)
        self.assertEqual(result["desktop_status_snapshot"], "written")
        for mock in self.io_mocks.values():
            mock.assert_called_once()

    def test_desktop_status_publication_cannot_change_monitoring_outcome(self) -> None:
        original = {"status": "partial", "success_count": 1, "fail_count": 1}

        def unavailable_writer() -> None:
            raise OSError("desktop directory unavailable")

        published = after_close.publish_desktop_monitoring_status(original, unavailable_writer)
        self.assertIs(published, original)
        self.assertEqual(published["status"], "partial")
        self.assertEqual(published["success_count"], 1)
        self.assertEqual(published["fail_count"], 1)
        self.assertEqual(published["desktop_status_snapshot"], "unavailable")

    def test_preview_mode_never_enters_the_execution_gate_or_worker(self) -> None:
        execution_calls = 0
        original_execute = after_close.execute

        def forbidden_execute(*_args: object, **_kwargs: object) -> dict[str, object]:
            nonlocal execution_calls
            execution_calls += 1
            raise AssertionError("preview mode must not execute monitoring")

        try:
            after_close.execute = forbidden_execute
            after_close.resolve = lambda: {
                "status": "ready",
                "active_codes": ["000300.CSI"],
                "completed_cohorts": ["first5"],
            }
            self.assertEqual(after_close.main([]), 0)
            self.assertEqual(execution_calls, 0)
        finally:
            after_close.execute = original_execute

    def test_explicit_execution_mode_preserves_weekend_preflight(self) -> None:
        # The explicit command-line execution path must still reject Sunday
        # before it can reach the resolver or worker. Use the current local
        # clock only at the CLI boundary; execute() itself is fully unit-tested
        # above with deterministic timestamps.
        original_execute = after_close.execute

        def weekend_execute() -> dict[str, object]:
            return original_execute(datetime(2026, 8, 16, 9, 0, tzinfo=timezone.utc))

        try:
            after_close.execute = weekend_execute
            # A restricted execution must be visible to Task Scheduler as a failure; otherwise a Sunday no-op looks like a completed update.
            self.assertEqual(after_close.main(["--execute", "--acknowledge-monitoring-only"]), 1)
            self.assertEqual(self.resolve_calls, 0)
        finally:
            after_close.execute = original_execute

    def test_backfill_ignores_a_historical_batch_with_a_smaller_authorized_scope(self) -> None:
        """A past one-route batch cannot be retrofitted into a later five-route gap."""
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "monitoring.db"
            connection = sqlite3.connect(database)
            try:
                connection.executescript(
                    """
                    CREATE TABLE daily_update_batches (
                        batch_id TEXT PRIMARY KEY,
                        target_trade_date TEXT NOT NULL,
                        status TEXT NOT NULL,
                        mode TEXT NOT NULL,
                        success_count INTEGER NOT NULL,
                        fail_count INTEGER NOT NULL
                    );
                    CREATE TABLE index_daily (
                        batch_id TEXT NOT NULL,
                        code TEXT NOT NULL,
                        canonical_code TEXT NOT NULL,
                        trade_date TEXT NOT NULL,
                        quality_status TEXT NOT NULL,
                        variant TEXT NOT NULL,
                        receipt_digest TEXT NOT NULL
                    );
                    CREATE TABLE source_receipt (
                        response_digest TEXT NOT NULL,
                        status TEXT NOT NULL,
                        code TEXT NOT NULL,
                        canonical_code TEXT NOT NULL,
                        provider_code TEXT NOT NULL,
                        variant TEXT NOT NULL,
                        actual_data_date TEXT NOT NULL,
                        target_trade_date TEXT NOT NULL,
                        batch_id TEXT NOT NULL
                    );
                    CREATE TABLE daily_update_items (
                        batch_id TEXT NOT NULL,
                        code TEXT NOT NULL,
                        target_trade_date TEXT NOT NULL,
                        status TEXT NOT NULL,
                        receipt_digest TEXT NOT NULL
                    );
                    """
                )
                connection.execute(
                    """INSERT INTO daily_update_batches
                       (batch_id, target_trade_date, status, mode, success_count, fail_count)
                       VALUES ('old-one-route', '20260817', 'success', 'scheduled', 1, 0)"""
                )
                connection.commit()
            finally:
                connection.close()

            class FakeRunner:
                db_path = database

            # The production helper requires its configured runtime path.  The
            # test replaces only the connection factory, preserving the same
            # read-only SQLite query and avoiding a test-only exception path.
            after_close.worker_module.runtime_connection = lambda path: sqlite3.connect(path)
            try:
                result = after_close.plan_automatic_backfill(
                    FakeRunner(),
                    ["000300.CSI", "000905.CSI", "000922.CSI", "H30269.CSI", "399971.SZ"],
                    datetime(2026, 8, 24, 8, 10, tzinfo=timezone.utc),
                )
            finally:
                after_close.worker_module.runtime_connection = self._runtime_connection
            self.assertEqual(result, {"status": "not_needed", "lookback_days": after_close.AUTOMATIC_BACKFILL_LOOKBACK_DAYS})

    def test_backfill_ignores_a_same_size_batch_with_different_identities(self) -> None:
        """Equal counts are insufficient: the historical identity set must match."""
        active_codes = ["000300.CSI", "000905.CSI", "000922.CSI", "H30269.CSI", "399971.SZ"]
        historical_codes = ["000001.SH", "000016.SH", "000510.SH", "000688.SH", "399006.SZ"]
        with tempfile.TemporaryDirectory() as directory:
            database = self._create_backfill_database(directory, historical_codes, success_count=5)
            result = self._plan_backfill(database, active_codes)
        self.assertEqual(result, {"status": "not_needed", "lookback_days": after_close.AUTOMATIC_BACKFILL_LOOKBACK_DAYS})

    def test_backfill_plans_only_the_missing_identity_for_an_exact_historical_scope(self) -> None:
        """A genuinely matching scope remains eligible, but only its gap is retried."""
        active_codes = ["000300.CSI", "000905.CSI", "000922.CSI", "H30269.CSI", "399971.SZ"]
        with tempfile.TemporaryDirectory() as directory:
            database = self._create_backfill_database(
                directory,
                active_codes,
                success_count=5,
                accepted_codes=active_codes[:-1],
            )
            result = self._plan_backfill(database, active_codes)
        self.assertEqual(result["status"], "planned")
        self.assertEqual(result["target_trade_date"], "20260817")
        self.assertEqual(result["codes"], ["399971.SZ"])

    def _plan_backfill(self, database: Path, active_codes: list[str]) -> dict[str, object]:
        class FakeRunner:
            db_path = database

        after_close.worker_module.runtime_connection = lambda path: sqlite3.connect(path)
        try:
            return after_close.plan_automatic_backfill(
                FakeRunner(),
                active_codes,
                datetime(2026, 8, 24, 8, 10, tzinfo=timezone.utc),
            )
        finally:
            after_close.worker_module.runtime_connection = self._runtime_connection

    @staticmethod
    def _create_backfill_database(
        directory: str,
        codes: list[str],
        *,
        success_count: int,
        accepted_codes: list[str] | None = None,
    ) -> Path:
        database = Path(directory) / "monitoring.db"
        accepted = set(accepted_codes or [])
        connection = sqlite3.connect(database)
        try:
            connection.executescript(
                """
                CREATE TABLE daily_update_batches (
                    batch_id TEXT PRIMARY KEY,
                    target_trade_date TEXT NOT NULL,
                    status TEXT NOT NULL,
                    mode TEXT NOT NULL,
                    success_count INTEGER NOT NULL,
                    fail_count INTEGER NOT NULL
                );
                CREATE TABLE index_daily (
                    batch_id TEXT NOT NULL, code TEXT NOT NULL, canonical_code TEXT NOT NULL,
                    provider_code TEXT NOT NULL, trade_date TEXT NOT NULL, quality_status TEXT NOT NULL,
                    variant TEXT NOT NULL, receipt_digest TEXT NOT NULL
                );
                CREATE TABLE source_receipt (
                    response_digest TEXT NOT NULL, status TEXT NOT NULL, code TEXT NOT NULL,
                    canonical_code TEXT NOT NULL, provider_code TEXT NOT NULL, variant TEXT NOT NULL,
                    actual_data_date TEXT NOT NULL, target_trade_date TEXT NOT NULL, batch_id TEXT NOT NULL
                );
                CREATE TABLE daily_update_items (
                    batch_id TEXT NOT NULL, code TEXT NOT NULL, target_trade_date TEXT NOT NULL,
                    status TEXT NOT NULL, receipt_digest TEXT NOT NULL
                );
                """
            )
            connection.execute(
                """INSERT INTO daily_update_batches
                   (batch_id, target_trade_date, status, mode, success_count, fail_count)
                   VALUES ('scheduled-batch', '20260817', 'success', 'scheduled', ?, 0)""",
                (success_count,),
            )
            for offset, code in enumerate(codes):
                digest = f"receipt-{offset}"
                is_accepted = code in accepted
                connection.execute(
                    """INSERT INTO daily_update_items
                       VALUES ('scheduled-batch', ?, '20260817', ?, ?)""",
                    (code, "updated" if is_accepted else "pending", digest if is_accepted else ""),
                )
                if is_accepted:
                    connection.execute(
                        """INSERT INTO source_receipt
                           VALUES (?, 'accepted', ?, ?, ?, 'PR', '20260817', '20260817', 'scheduled-batch')""",
                        (digest, code, code, code),
                    )
                    connection.execute(
                        """INSERT INTO index_daily
                           VALUES ('scheduled-batch', ?, ?, ?, '20260817', 'accepted', 'PR', ?)""",
                        (code, code, code, digest),
                    )
            connection.commit()
        finally:
            connection.close()
        return database


if __name__ == "__main__":
    unittest.main()
