"""Offline tests for audit-gated after-close monitoring delegation."""
from __future__ import annotations

import base64
import json
import sqlite3
import sys
import tempfile
import unittest
from contextlib import ExitStack
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import guanlan_update_worker as worker_module
import desktop_monitoring_snapshot as desktop_snapshot
from guanlan_update_worker import DailyUpdateWorker
from tools import run_authorized_after_close_monitoring as after_close


class RecordingWorker(DailyUpdateWorker):
    def __init__(self, database: Path) -> None:
        super().__init__(db_path=database, clock=lambda: datetime(2026, 8, 14, tzinfo=timezone.utc))
        self.calls: list[tuple[object, str]] = []

    def run_once(self, target_trade_date=None, codes=None, mode="manual", **_kwargs):  # type: ignore[override]
        self.calls.append((None if codes is None else list(codes), mode))
        return {"status": "success", "success_count": len(codes or []), "fail_count": 0, "batch_id": "recording-batch"}


class AfterCloseMonitoringTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.io_patches = ExitStack()
        self.addCleanup(self.io_patches.close)
        # Preserve the publisher wrappers under test. Only their default I/O
        # writers are replaced; explicit writer success/failure fixtures below
        # still exercise the real wrapper and its unchanged result contract.
        for target in (
            "desktop_monitoring_market_snapshot.write_local_monitoring_market_snapshot",
            "desktop_research_evidence_snapshot.write_local_research_evidence_snapshot",
            "desktop_runtime_metric_coverage_snapshot.write_runtime_metric_coverage_snapshot",
            "desktop_runtime_metric_observation_snapshot.write_runtime_metric_observation_snapshot",
            "desktop_retained_metric_observation_snapshot.write_retained_metric_observation_snapshot",
        ):
            self.io_patches.enter_context(patch(target, return_value=None))
        for target, counts in (
            ("tools.export_desktop_history_coverage.export", (0, 0)),
            ("tools.export_desktop_catalog_history.export", (0, 0, 0)),
            ("tools.export_desktop_metric_coverage.export", (0, 0)),
        ):
            self.io_patches.enter_context(patch(target, return_value=counts))
        # This suite separately exercises the real status writer against a
        # synthetic database. Stub only the orchestration wrapper, leaving
        # those explicit temporary-file status assertions intact.
        self.io_patches.enter_context(patch.object(
            after_close, "publish_desktop_monitoring_status",
            side_effect=lambda outcome: dict(outcome, desktop_status_snapshot="written")))
        self.io_patches.enter_context(patch.object(
            after_close, "BasicMetricsMonitor",
            side_effect=AssertionError("orchestration test must inject metric collector")))
        self.io_patches.enter_context(patch.object(
            after_close, "refresh_completed_metric_sources",
            side_effect=lambda outcome, *args, **kwargs: outcome))
        # These dependencies are imported inside execute, so patch the owning
        # modules as well as the module-level writer dependencies above.
        self.io_patches.enter_context(patch(
            "tools.recover_basic_metric_gap.recover",
            side_effect=lambda outcome, *args, **kwargs: outcome))
        self.io_patches.enter_context(patch(
            "daily_valuation.sync.refresh_after_sync",
            return_value={"status": "materialized", "indices": []}))
        self.database = Path(self.temporary.name) / "runtime.db"
        self.original_runtime_db = worker_module.RUNTIME_DB
        self.original_connection = worker_module.runtime_connection
        self.original_resolve = after_close.resolve
        self.original_collect_metrics = after_close.collect_admitted_basic_metrics
        worker_module.RUNTIME_DB = self.database

        def connection(_path=worker_module.RUNTIME_DB):
            result = sqlite3.connect(self.database, isolation_level=None)
            result.row_factory = sqlite3.Row
            return result

        worker_module.runtime_connection = connection

    def tearDown(self) -> None:
        worker_module.RUNTIME_DB = self.original_runtime_db
        worker_module.runtime_connection = self.original_connection
        after_close.resolve = self.original_resolve
        after_close.collect_admitted_basic_metrics = self.original_collect_metrics
        self.temporary.cleanup()

    @staticmethod
    def _friday_after_close() -> datetime:
        """Use a fixed China-after-close instant so these gate tests do not depend on the host weekday."""
        return datetime(2026, 8, 14, 9, 0, tzinfo=timezone.utc)

    def test_default_retry_scope_stays_first_five(self) -> None:
        recording = RecordingWorker(self.database)
        result = recording.run_retry_cycle(sleep=lambda _seconds: None)
        self.assertEqual(result["status"], "success")
        self.assertEqual(recording.calls, [(None, "scheduled")])

    def test_explicit_audited_scope_is_used_for_first_attempt(self) -> None:
        recording = RecordingWorker(self.database)
        result = recording.run_retry_cycle(codes=["000300.CSI", "000905.CSI"], sleep=lambda _seconds: None)
        self.assertEqual(result["status"], "success")
        self.assertEqual(recording.calls, [(["000300.CSI", "000905.CSI"], "scheduled")])

    def test_same_day_complete_batch_is_reused_only_with_exact_receipt_binding(self) -> None:
        connection = worker_module.runtime_connection(self.database)
        connection.executescript(
            """CREATE TABLE daily_update_batches(
                   batch_id TEXT, target_trade_date TEXT, mode TEXT, status TEXT,
                   success_count INTEGER, fail_count INTEGER, ended_at TEXT);
               CREATE TABLE daily_update_items(
                   batch_id TEXT, code TEXT, target_trade_date TEXT, status TEXT,
                   receipt_digest TEXT);
               CREATE TABLE index_daily(
                   batch_id TEXT, code TEXT, trade_date TEXT, quality_status TEXT,
                   canonical_code TEXT, provider_code TEXT, variant TEXT,
                   receipt_digest TEXT);
               CREATE TABLE source_receipt(
                   batch_id TEXT, response_digest TEXT, status TEXT,
                   canonical_code TEXT, provider_code TEXT, variant TEXT,
                   target_trade_date TEXT, actual_data_date TEXT);"""
        )
        codes = ["000300.CSI", "000905.CSI"]
        connection.execute(
            "INSERT INTO daily_update_batches VALUES(?,?,?,?,?,?,?)",
            ("same-day", "20260814", "scheduled", "success", 2, 0, "2026-08-14T17:00:00"),
        )
        for code in codes:
            digest = f"digest-{code}"
            connection.execute(
                "INSERT INTO daily_update_items VALUES(?,?,?,?,?)",
                ("same-day", code, "20260814", "updated", digest),
            )
            connection.execute(
                "INSERT INTO index_daily VALUES(?,?,?,?,?,?,?,?)",
                ("same-day", code, "20260814", "accepted", code, code, "PR", digest),
            )
            connection.execute(
                "INSERT INTO source_receipt VALUES(?,?,?,?,?,?,?,?)",
                ("same-day", digest, "accepted", code, code, "PR", "20260814", "20260814"),
            )
        connection.close()

        class ExistingWorker:
            db_path = self.database

        self.assertEqual(
            after_close.existing_complete_current_batch(ExistingWorker(), codes, self._friday_after_close()),
            "same-day",
        )
        connection = worker_module.runtime_connection(self.database)
        connection.execute(
            "UPDATE daily_update_items SET receipt_digest='tampered' WHERE code='000905.CSI'"
        )
        connection.close()
        self.assertIsNone(
            after_close.existing_complete_current_batch(ExistingWorker(), codes, self._friday_after_close())
        )

    def test_partial_same_day_coverage_reports_only_missing_codes(self) -> None:
        connection = worker_module.runtime_connection(self.database)
        connection.executescript(
            """CREATE TABLE daily_update_batches(
                   batch_id TEXT, target_trade_date TEXT, mode TEXT, status TEXT,
                   success_count INTEGER, fail_count INTEGER, ended_at TEXT, started_at TEXT);
               CREATE TABLE daily_update_items(
                   batch_id TEXT, code TEXT, target_trade_date TEXT, status TEXT,
                   receipt_digest TEXT);
               CREATE TABLE index_daily(
                   batch_id TEXT, code TEXT, trade_date TEXT, quality_status TEXT,
                   canonical_code TEXT, provider_code TEXT, variant TEXT,
                   receipt_digest TEXT);
               CREATE TABLE source_receipt(
                   batch_id TEXT, response_digest TEXT, status TEXT,
                   canonical_code TEXT, provider_code TEXT, variant TEXT,
                   target_trade_date TEXT, actual_data_date TEXT);"""
        )
        codes = ["000300.CSI", "000905.CSI", "000950.CSI"]
        connection.execute(
            "INSERT INTO daily_update_batches VALUES(?,?,?,?,?,?,?,?)",
            ("partial", "20260814", "scheduled", "exception", 2, 1, "2026-08-14T17:00:00", "2026-08-14T16:59:00"),
        )
        for code in codes[:2]:
            digest = f"digest-{code}"
            connection.execute("INSERT INTO daily_update_items VALUES(?,?,?,?,?)", ("partial", code, "20260814", "updated", digest))
            connection.execute("INSERT INTO index_daily VALUES(?,?,?,?,?,?,?,?)", ("partial", code, "20260814", "accepted", code, code, "PR", digest))
            connection.execute("INSERT INTO source_receipt VALUES(?,?,?,?,?,?,?,?)", ("partial", digest, "accepted", code, code, "PR", "20260814", "20260814"))
        connection.close()

        class ExistingWorker:
            db_path = self.database

        coverage = after_close.current_scope_coverage(ExistingWorker(), codes, self._friday_after_close())
        self.assertEqual(coverage["accepted_codes"], codes[:2])
        self.assertEqual(coverage["missing_codes"], [codes[2]])
        self.assertEqual(coverage["batch_ids"], ["partial"])

    def test_missing_scheduled_first_five_audit_delegates_to_the_initial_executor(self) -> None:
        after_close.resolve = lambda: {"status": "restricted", "error_code": "first5_e2e_audit_missing_or_not_passed"}
        expected = {"status": "success", "success_count": 5, "fail_count": 0, "initial_first5_batch": True, "monitoring_only": True, "formal_valuation": "disabled"}
        with patch("tools.run_first5_initial_monitoring.execute", return_value=expected) as initial:
            result = after_close.execute(now=self._friday_after_close())
        initial.assert_called_once_with(now=self._friday_after_close())
        self.assertIs(result, expected)
        self.assertEqual(result["success_count"], 5)
        self.assertEqual(result["formal_valuation"], "disabled")
    def test_invalid_historical_first_five_audit_never_restarts_initial_executor(self) -> None:
        after_close.resolve = lambda: {"status": "restricted", "error_code": "first5_e2e_audit_current_validation_failed"}
        with patch("tools.run_first5_initial_monitoring.execute") as initial:
            result = after_close.execute(now=self._friday_after_close())
        initial.assert_not_called()
        self.assertEqual(result["status"], "restricted")
        self.assertEqual(result["error_code"], "first5_e2e_audit_current_validation_failed")
        self.assertEqual(result["formal_valuation"], "disabled")

    def test_entrypoint_never_starts_worker_when_scope_is_restricted(self) -> None:
        after_close.resolve = lambda: {"status": "restricted", "error_code": "audit_missing"}
        original_status_publication = after_close.publish_desktop_monitoring_status
        publications: list[dict[str, object]] = []

        def publish_status(outcome: dict[str, object]) -> dict[str, object]:
            publications.append(dict(outcome))
            outcome["desktop_status_snapshot"] = "written"
            return outcome

        after_close.publish_desktop_monitoring_status = publish_status
        try:
            result = after_close.execute(now=self._friday_after_close())
        finally:
            after_close.publish_desktop_monitoring_status = original_status_publication

        self.assertEqual(result["status"], "restricted")
        self.assertEqual(result["error_code"], "audit_missing")
        self.assertTrue(result["monitoring_only"])
        self.assertEqual(result["formal_valuation"], "disabled")
        self.assertEqual(result["desktop_status_snapshot"], "written")
        self.assertEqual(len(publications), 1)
        self.assertEqual(publications[0]["status"], "restricted")

    def test_entrypoint_delegates_only_the_resolved_scope(self) -> None:
        after_close.resolve = lambda: {"status": "ready", "active_codes": ["000300.CSI", "000905.CSI"], "completed_cohorts": ["first5"], "formal_valuation": "disabled"}
        calls: list[tuple[list[str], str]] = []
        metric_calls: list[list[str]] = []

        class FakeWorker:
            def run_retry_cycle(self, *, codes, mode):
                calls.append((list(codes), mode))
                return {"status": "success", "success_count": 2, "fail_count": 0}

        def collect_metrics(outcome, price_codes, now=None):
            metric_calls.append(list(price_codes))
            result = dict(outcome)
            result.update({"basic_metrics_monitoring": "restricted", "basic_metrics_error_code": "license_unverified", "basic_metrics_attempt_count": 1, "basic_metrics_route_count": 2})
            return result

        original_worker = after_close.DailyUpdateWorker
        original_status_publication = after_close.publish_desktop_monitoring_status
        original_market_publication = after_close.publish_desktop_monitoring_market
        original_history_publication = after_close.publish_desktop_retained_history
        original_research_evidence_publication = after_close.publish_desktop_research_evidence
        original_runtime_metric_publication = after_close.publish_desktop_runtime_metric_coverage
        original_runtime_metric_observation_publication = after_close.publish_desktop_runtime_metric_observations
        original_retained_metric_observation_publication = after_close.publish_desktop_retained_metric_observations
        after_close.DailyUpdateWorker = FakeWorker
        after_close.collect_admitted_basic_metrics = collect_metrics
        after_close.publish_desktop_monitoring_status = lambda outcome: outcome
        after_close.publish_desktop_monitoring_market = lambda outcome: outcome
        after_close.publish_desktop_retained_history = lambda outcome: outcome
        after_close.publish_desktop_research_evidence = lambda outcome: outcome
        after_close.publish_desktop_runtime_metric_coverage = lambda outcome: outcome
        after_close.publish_desktop_runtime_metric_observations = lambda outcome: outcome
        after_close.publish_desktop_retained_metric_observations = lambda outcome: outcome
        try:
            result = after_close.execute(now=self._friday_after_close())
        finally:
            after_close.DailyUpdateWorker = original_worker
            after_close.publish_desktop_monitoring_status = original_status_publication
            after_close.publish_desktop_monitoring_market = original_market_publication
            after_close.publish_desktop_retained_history = original_history_publication
            after_close.publish_desktop_research_evidence = original_research_evidence_publication
            after_close.publish_desktop_runtime_metric_coverage = original_runtime_metric_publication
            after_close.publish_desktop_runtime_metric_observations = original_runtime_metric_observation_publication
            after_close.publish_desktop_retained_metric_observations = original_retained_metric_observation_publication
        self.assertEqual(calls, [(["000300.CSI", "000905.CSI"], "scheduled")])
        self.assertEqual(metric_calls, [["000300.CSI", "000905.CSI"]])
        self.assertEqual(result["active_route_count"], 2)
        self.assertEqual(result["formal_valuation"], "disabled")
        self.assertEqual(result["basic_metrics_monitoring"], "restricted")
        self.assertEqual(result["basic_metrics_error_code"], "license_unverified")
        self.assertEqual(result["basic_metrics_attempt_count"], 1)
        self.assertEqual(result["basic_metrics_route_count"], 2)

    def test_clean_current_scope_is_projected_before_an_older_backfill(self) -> None:
        """The 17:15 first-five audit must not wait for a historical repair."""
        after_close.resolve = lambda: {
            "status": "ready",
            "active_codes": ["000300.CSI", "000905.CSI"],
            "completed_cohorts": ["first5"],
            "formal_valuation": "disabled",
        }
        events: list[str] = []

        class CleanWorker:
            def run_retry_cycle(self, *, codes, mode):
                self.codes = list(codes)
                self.mode = mode
                return {"status": "success", "success_count": 2, "fail_count": 0}

        worker = CleanWorker()

        def publish_status(outcome):
            events.append("status")
            return outcome

        def publish_market(outcome):
            events.append("market")
            return outcome

        def recover(outcome, runner, codes, instant):
            self.assertEqual(events, ["status", "market"])
            self.assertIs(runner, worker)
            self.assertEqual(list(codes), ["000300.CSI", "000905.CSI"])
            events.append("backfill")
            result = dict(outcome)
            result["automatic_backfill"] = {"status": "pending"}
            result["automatic_backfill_pending"] = True
            return result

        with (
            patch.object(after_close, "DailyUpdateWorker", return_value=worker),
            patch.object(after_close, "publish_desktop_monitoring_status", side_effect=publish_status),
            patch.object(after_close, "publish_desktop_monitoring_market", side_effect=publish_market),
            patch.object(after_close, "recover_one_automatic_backfill", side_effect=recover),
            patch.object(after_close, "collect_admitted_basic_metrics", side_effect=lambda outcome, *_args, **_kwargs: outcome),
            patch.object(after_close, "publish_desktop_retained_history", side_effect=lambda outcome: outcome),
            patch.object(after_close, "publish_desktop_research_evidence", side_effect=lambda outcome: outcome),
            patch.object(after_close, "publish_desktop_runtime_metric_coverage", side_effect=lambda outcome: outcome),
            patch.object(after_close, "publish_desktop_runtime_metric_observations", side_effect=lambda outcome: outcome),
            patch.object(after_close, "publish_desktop_retained_metric_observations", side_effect=lambda outcome: outcome),
        ):
            result = after_close.execute(now=self._friday_after_close())

        self.assertEqual(worker.codes, ["000300.CSI", "000905.CSI"])
        self.assertEqual(worker.mode, "scheduled")
        self.assertEqual(events, ["status", "market", "backfill"])
        self.assertEqual(result["status"], "success")
        self.assertTrue(result["automatic_backfill_pending"])
        self.assertEqual(result["formal_valuation"], "disabled")

    def test_current_status_envelope_survives_later_older_backfill_exception(self) -> None:
        """A later old-date repair must not eclipse the current trading-day UI state.

        This is deliberately an integration-style offline regression: the
        after-close entrypoint writes a real signed status envelope from a
        temporary database, then the simulated backfill appends an older
        exception.  Rebuilding the envelope must still select the newer target
        date, regardless of the older row's later write timestamp.
        """
        status_directory = Path(self.temporary.name) / "desktop-status"
        rebuilt_directory = Path(self.temporary.name) / "desktop-status-rebuilt"
        current_target = "20260814"
        older_target = "20260813"
        active_codes = ["000300.CSI", "000905.CSI"]
        original_snapshot_db = desktop_snapshot.RUNTIME_DB
        original_rollout = desktop_snapshot._resolve_rollout_state
        desktop_snapshot.RUNTIME_DB = self.database
        desktop_snapshot._resolve_rollout_state = lambda: {
            "activeRouteCount": 5,
            "completedCohortCount": 1,
            "nextStage": "mvp20",
            "nextStageRouteCount": 20,
            "nextStageState": "ready",
            "formalState": "disabled",
        }

        class DatabaseWorker:
            def __init__(self, database: Path) -> None:
                self.db_path = database
                self.calls: list[tuple[list[str], str]] = []

            def run_retry_cycle(self, *, codes, mode):
                self.calls.append((list(codes), mode))
                connection = sqlite3.connect(self.db_path)
                try:
                    connection.executescript(
                        """
                        CREATE TABLE daily_update_batches(batch_id TEXT PRIMARY KEY, status TEXT NOT NULL);
                        CREATE TABLE daily_update_items(batch_id TEXT NOT NULL, code TEXT NOT NULL, target_trade_date TEXT NOT NULL, status TEXT NOT NULL, error_code TEXT NOT NULL DEFAULT '', last_valid_date TEXT NOT NULL DEFAULT '', attempt_count INTEGER NOT NULL DEFAULT 0, updated_at TEXT NOT NULL);
                        CREATE TABLE index_daily(code TEXT NOT NULL, trade_date TEXT NOT NULL, batch_id TEXT NOT NULL, receipt_digest TEXT NOT NULL, quality_status TEXT NOT NULL);
                        CREATE TABLE source_receipt(batch_id TEXT NOT NULL, response_digest TEXT NOT NULL, status TEXT NOT NULL);
                        """
                    )
                    connection.execute("INSERT INTO daily_update_batches VALUES('current', 'success')")
                    for code in codes:
                        digest = f"receipt-{code}"
                        connection.execute(
                            "INSERT INTO daily_update_items VALUES(?,?,?,?,?,?,?,?)",
                            ("current", code, current_target, "updated", "", current_target, 1, "2026-08-14T17:01:00"),
                        )
                        connection.execute(
                            "INSERT INTO index_daily VALUES(?,?,?,?,?)",
                            (code, current_target, "current", digest, "accepted"),
                        )
                        connection.execute("INSERT INTO source_receipt VALUES(?,?,?)", ("current", digest, "accepted"))
                    connection.commit()
                finally:
                    connection.close()
                return {"status": "success", "success_count": len(codes), "fail_count": 0}

        worker = DatabaseWorker(self.database)
        events: list[str] = []

        def publish_status(outcome):
            events.append("status")
            desktop_snapshot.write_local_monitoring_status_snapshot(
                self.database, status_directory, self._friday_after_close()
            )
            result = dict(outcome)
            result["desktop_status_snapshot"] = "written"
            return result

        def append_older_exception(outcome, runner, codes, instant):
            self.assertEqual(events, ["status", "market"])
            self.assertIs(runner, worker)
            self.assertEqual(list(codes), active_codes)
            connection = sqlite3.connect(self.database)
            try:
                connection.execute("INSERT INTO daily_update_batches VALUES('older-recovery', 'exception')")
                connection.execute(
                    "INSERT INTO daily_update_items VALUES(?,?,?,?,?,?,?,?)",
                    ("older-recovery", "000300.CSI", older_target, "exception", "duplicate_trade_date", "20260812", 1, "2026-08-14T17:02:00"),
                )
                connection.commit()
            finally:
                connection.close()
            events.append("backfill")
            result = dict(outcome)
            result["automatic_backfill"] = {"status": "pending", "target_trade_date": older_target}
            result["automatic_backfill_pending"] = True
            return result

        def payload_entry(directory: Path) -> dict[str, object]:
            envelope = json.loads((directory / desktop_snapshot.SNAPSHOT_FILE.name).read_text(encoding="utf-8"))
            payload = base64.b64decode(envelope["payloadBase64"], validate=True)
            entries = json.loads(payload.decode("utf-8"))["entries"]
            return next(entry for entry in entries if entry["canonicalId"] == "000300")

        try:
            with (
                patch.object(after_close, "resolve", return_value={"status": "ready", "active_codes": active_codes, "completed_cohorts": ["first5"], "formal_valuation": "disabled"}),
                patch.object(after_close, "DailyUpdateWorker", return_value=worker),
                # This regression owns snapshot ordering only; its minimal DB
                # is created by the fake worker, not the real schema bootstrap.
                patch.object(after_close, "verify_current_scheduled_chain", return_value=None),
                patch.object(after_close, "publish_desktop_monitoring_status", side_effect=publish_status),
                patch.object(after_close, "publish_desktop_monitoring_market", side_effect=lambda outcome: (events.append("market"), outcome)[1]),
                patch.object(after_close, "recover_one_automatic_backfill", side_effect=append_older_exception),
                patch.object(after_close, "collect_admitted_basic_metrics", side_effect=lambda outcome, *_args, **_kwargs: outcome),
                patch.object(after_close, "publish_desktop_retained_history", side_effect=lambda outcome: outcome),
                patch.object(after_close, "publish_desktop_research_evidence", side_effect=lambda outcome: outcome),
                patch.object(after_close, "publish_desktop_runtime_metric_coverage", side_effect=lambda outcome: outcome),
                patch.object(after_close, "publish_desktop_runtime_metric_observations", side_effect=lambda outcome: outcome),
                patch.object(after_close, "publish_desktop_retained_metric_observations", side_effect=lambda outcome: outcome),
            ):
                result = after_close.execute(now=self._friday_after_close())

            current_entry = payload_entry(status_directory)
            desktop_snapshot.write_local_monitoring_status_snapshot(
                self.database, rebuilt_directory, self._friday_after_close()
            )
            rebuilt_entry = payload_entry(rebuilt_directory)
        finally:
            desktop_snapshot.RUNTIME_DB = original_snapshot_db
            desktop_snapshot._resolve_rollout_state = original_rollout

        self.assertEqual(worker.calls, [(active_codes, "scheduled")])
        self.assertEqual(events, ["status", "market", "backfill"])
        self.assertEqual(result["status"], "success")
        self.assertTrue(result["automatic_backfill_pending"])
        self.assertEqual(result["formal_valuation"], "disabled")
        for entry in (current_entry, rebuilt_entry):
            self.assertEqual(entry["monitoringState"], "updated")
            self.assertEqual(entry["targetTradeDate"], current_target)
            self.assertEqual(entry["lastValidTradeDate"], current_target)

    def test_partial_resolved_scope_is_blocked_before_status_projection(self) -> None:
        after_close.resolve = lambda: {
            "status": "ready",
            "active_codes": ["000300.CSI", "000905.CSI"],
            "completed_cohorts": ["first5"],
            "formal_valuation": "disabled",
        }

        class PartialWorker:
            def run_retry_cycle(self, *, codes, mode):
                self.codes = list(codes)
                self.mode = mode
                return {"status": "success", "success_count": 1, "fail_count": 0}

        original_worker = after_close.DailyUpdateWorker
        original_status = after_close.publish_desktop_monitoring_status
        original_market = after_close.publish_desktop_monitoring_market
        original_history = after_close.publish_desktop_retained_history
        original_research = after_close.publish_desktop_research_evidence
        original_metrics = after_close.publish_desktop_runtime_metric_coverage
        original_runtime_metric_observations = after_close.publish_desktop_runtime_metric_observations
        original_retained_observations = after_close.publish_desktop_retained_metric_observations
        worker = PartialWorker()
        try:
            after_close.DailyUpdateWorker = lambda: worker
            after_close.publish_desktop_monitoring_status = lambda outcome: outcome
            after_close.publish_desktop_monitoring_market = lambda outcome: outcome
            after_close.publish_desktop_retained_history = lambda outcome: outcome
            after_close.publish_desktop_research_evidence = lambda outcome: outcome
            after_close.publish_desktop_runtime_metric_coverage = lambda outcome: outcome
            after_close.publish_desktop_runtime_metric_observations = lambda outcome: outcome
            after_close.publish_desktop_retained_metric_observations = lambda outcome: outcome
            result = after_close.execute(now=self._friday_after_close())
        finally:
            after_close.DailyUpdateWorker = original_worker
            after_close.publish_desktop_monitoring_status = original_status
            after_close.publish_desktop_monitoring_market = original_market
            after_close.publish_desktop_retained_history = original_history
            after_close.publish_desktop_research_evidence = original_research
            after_close.publish_desktop_runtime_metric_coverage = original_metrics
            after_close.publish_desktop_runtime_metric_observations = original_runtime_metric_observations
            after_close.publish_desktop_retained_metric_observations = original_retained_observations

        self.assertEqual(worker.codes, ["000300.CSI", "000905.CSI"])
        self.assertEqual(worker.mode, "scheduled")
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(result["error_code"], "authorized_scope_incomplete")
        self.assertEqual(result["active_route_count"], 2)
        self.assertEqual(result["automatic_backfill"]["status"], "not_eligible")
        self.assertEqual(result["basic_metrics_monitoring"], "not_attempted")
        self.assertEqual(result["basic_metrics_error_code"], "price_batch_not_success")
        self.assertEqual(result["basic_metrics_attempt_count"], 0)

    def test_backfill_planner_selects_only_the_oldest_missing_audited_code(self) -> None:
        connection = worker_module.runtime_connection(self.database)
        try:
            connection.executescript(
                """CREATE TABLE daily_update_batches(batch_id TEXT, target_trade_date TEXT, status TEXT, mode TEXT, success_count INTEGER, fail_count INTEGER);
                   CREATE TABLE index_daily(code TEXT, trade_date TEXT, quality_status TEXT, canonical_code TEXT, provider_code TEXT, variant TEXT, receipt_digest TEXT, batch_id TEXT);
                   CREATE TABLE source_receipt(response_digest TEXT, status TEXT, code TEXT, canonical_code TEXT, provider_code TEXT, variant TEXT, actual_data_date TEXT, target_trade_date TEXT, batch_id TEXT);
                   CREATE TABLE daily_update_items(batch_id TEXT, code TEXT, target_trade_date TEXT, status TEXT, receipt_digest TEXT);"""
            )
            connection.executemany(
                "INSERT INTO daily_update_batches VALUES(?,?,?,?,?,?)",
                [("a", "20260812", "success", "scheduled", 2, 0), ("b", "20260813", "success", "scheduled", 2, 0)],
            )
            connection.executemany(
                "INSERT INTO index_daily VALUES(?,?,?,?,?,?,?,?)",
                [
                    ("000300.CSI", "20260812", "accepted", "000300.CSI", "000300.CSI", "PR", "a300", "a"),
                    ("000300.CSI", "20260813", "accepted", "000300.CSI", "000300.CSI", "PR", "b300", "b"),
                    ("000905.CSI", "20260813", "accepted", "000905.CSI", "000905.CSI", "PR", "b905", "b"),
                ],
            )
            connection.executemany(
                "INSERT INTO source_receipt VALUES(?,?,?,?,?,?,?,?,?)",
                [
                    ("a300", "accepted", "000300.CSI", "000300.CSI", "000300.CSI", "PR", "20260812", "20260812", "a"),
                    ("b300", "accepted", "000300.CSI", "000300.CSI", "000300.CSI", "PR", "20260813", "20260813", "b"),
                    ("b905", "accepted", "000905.CSI", "000905.CSI", "000905.CSI", "PR", "20260813", "20260813", "b"),
                ],
            )
            connection.executemany(
                "INSERT INTO daily_update_items VALUES(?,?,?,?,?)",
                [
                    ("a", "000300.CSI", "20260812", "updated", "a300"),
                    ("a", "000905.CSI", "20260812", "updated", ""),
                    ("b", "000300.CSI", "20260813", "updated", "b300"),
                    ("b", "000905.CSI", "20260813", "updated", "b905"),
                ],
            )
        finally:
            connection.close()

        class Runner:
            db_path = self.database

        planned = after_close.plan_automatic_backfill(
            Runner(), ["000300.CSI", "000905.CSI"], self._friday_after_close()
        )
        self.assertEqual(planned["status"], "planned")
        self.assertEqual(planned["target_trade_date"], "20260812")
        self.assertEqual(planned["codes"], ["000905.CSI"])

    def test_recovery_uses_auditable_automatic_mode_and_marks_failure_pending(self) -> None:
        calls: list[tuple[str, list[str], str]] = []

        class Runner:
            def run_once(self, target, codes, mode):
                calls.append((target, list(codes), mode))
                return {"status": "restricted", "error_code": "license_unverified"}

        original_planner = after_close.plan_automatic_backfill
        try:
            after_close.plan_automatic_backfill = lambda *_args: {"status": "planned", "target_trade_date": "20260812", "codes": ["000905.CSI"]}
            result = after_close.recover_one_automatic_backfill(
                {"status": "success", "success_count": 2, "fail_count": 0},
                Runner(), ["000300.CSI", "000905.CSI"], self._friday_after_close(),
            )
        finally:
            after_close.plan_automatic_backfill = original_planner
        self.assertEqual(calls, [("20260812", ["000905.CSI"], worker_module.AUTOMATIC_BACKFILL_MODE)])
        self.assertTrue(result["automatic_backfill_pending"])
        self.assertEqual(result["status"], "success")

    def test_automatic_backfill_mode_permits_only_a_historical_target(self) -> None:
        # This case verifies legacy date guards, not v2 route ownership.
        import production_adapters
        policy = patch.object(production_adapters, "active_policy", return_value=None)
        policy.start()
        self.addCleanup(policy.stop)
        current = self._friday_after_close()
        self.assertTrue(worker_module._valid_target_date("20260813", current, worker_module.AUTOMATIC_BACKFILL_MODE))
        # The shared parser accepts ``<=`` for all historical-capable modes;
        # ``run_once`` owns the stricter write-capable backfill boundary.
        blocked = DailyUpdateWorker(db_path=self.database, clock=lambda: current).run_once(
            "20260814", [], mode=worker_module.AUTOMATIC_BACKFILL_MODE
        )
        self.assertEqual(blocked["status"], "blocked")
        self.assertEqual(blocked["error_code"], "backfill_target_must_be_historical")
        too_old = DailyUpdateWorker(db_path=self.database, clock=lambda: current).run_once(
            "20260713", [], mode=worker_module.AUTOMATIC_BACKFILL_MODE
        )
        self.assertEqual(too_old["status"], "blocked")
        self.assertEqual(too_old["error_code"], "automatic_backfill_target_outside_recovery_window")

    def test_price_schedule_collects_admitted_basic_metrics_after_full_price_success(self) -> None:
        after_close.resolve = lambda: {"status": "ready", "active_codes": ["000300.CSI"], "completed_cohorts": ["first5"], "formal_valuation": "disabled"}
        metric_calls: list[tuple[list[str], datetime | None]] = []

        class FakeWorker:
            def run_retry_cycle(self, *, codes, mode):
                self.codes, self.mode = list(codes), mode
                return {"status": "success", "success_count": 1, "fail_count": 0}

        def collect_metrics(outcome, price_codes, now=None):
            metric_calls.append((list(price_codes), now))
            result = dict(outcome)
            result.update({"basic_metrics_monitoring": "success", "basic_metrics_attempt_count": 1, "basic_metrics_route_count": 1})
            return result

        original_worker = after_close.DailyUpdateWorker
        original_status = after_close.publish_desktop_monitoring_status
        original_market = after_close.publish_desktop_monitoring_market
        original_history = after_close.publish_desktop_retained_history
        original_research = after_close.publish_desktop_research_evidence
        original_metrics = after_close.publish_desktop_runtime_metric_coverage
        original_observations = after_close.publish_desktop_runtime_metric_observations
        original_retained_observations = after_close.publish_desktop_retained_metric_observations
        try:
            after_close.DailyUpdateWorker = FakeWorker
            after_close.collect_admitted_basic_metrics = collect_metrics
            after_close.publish_desktop_monitoring_status = lambda outcome: outcome
            after_close.publish_desktop_monitoring_market = lambda outcome: outcome
            after_close.publish_desktop_retained_history = lambda outcome: outcome
            after_close.publish_desktop_research_evidence = lambda outcome: outcome
            after_close.publish_desktop_runtime_metric_coverage = lambda outcome: outcome
            after_close.publish_desktop_runtime_metric_observations = lambda outcome: outcome
            after_close.publish_desktop_retained_metric_observations = lambda outcome: outcome
            result = after_close.execute(now=self._friday_after_close())
        finally:
            after_close.DailyUpdateWorker = original_worker
            after_close.publish_desktop_monitoring_status = original_status
            after_close.publish_desktop_monitoring_market = original_market
            after_close.publish_desktop_retained_history = original_history
            after_close.publish_desktop_research_evidence = original_research
            after_close.publish_desktop_runtime_metric_coverage = original_metrics
            after_close.publish_desktop_runtime_metric_observations = original_observations
            after_close.publish_desktop_retained_metric_observations = original_retained_observations
        self.assertEqual(result["status"], "success")
        self.assertEqual(metric_calls, [(["000300.CSI"], self._friday_after_close())])
        self.assertEqual(result["basic_metrics_monitoring"], "success")
        self.assertEqual(result["basic_metrics_attempt_count"], 1)
        self.assertEqual(result["basic_metrics_route_count"], 1)

    def test_pending_cohort_never_reduces_the_established_daily_scope(self) -> None:
        active_codes = ["000300.CSI", "000905.CSI", "000922.CSI", "H30269.CSI", "399971.SZ"]
        calls: list[list[str]] = []
        metric_price_scopes: list[list[str]] = []

        class FakeWorker:
            def run_retry_cycle(self, *, codes, mode):
                calls.append(list(codes))
                if mode != "scheduled":
                    raise AssertionError("established scope must keep scheduled mode")
                return {"status": "success", "success_count": len(codes), "fail_count": 0}

        def collect_metrics(outcome, price_codes, now=None):
            metric_price_scopes.append(list(price_codes))
            result = dict(outcome)
            # The real collector performs the separate two-route intersection;
            # this entrypoint test verifies that it receives the complete,
            # audited price scope rather than a pending expansion subset.
            result.update({"basic_metrics_monitoring": "restricted", "basic_metrics_error_code": "license_unverified", "basic_metrics_attempt_count": 1, "basic_metrics_route_count": 2})
            return result

        original_worker = after_close.DailyUpdateWorker
        original_status = after_close.publish_desktop_monitoring_status
        original_market = after_close.publish_desktop_monitoring_market
        original_history = after_close.publish_desktop_retained_history
        original_research = after_close.publish_desktop_research_evidence
        original_metrics = after_close.publish_desktop_runtime_metric_coverage
        original_runtime_metric_observations = after_close.publish_desktop_runtime_metric_observations
        original_retained_observations = after_close.publish_desktop_retained_metric_observations
        try:
            after_close.resolve = lambda: {
                "status": "ready", "active_codes": active_codes, "completed_cohorts": ["first5"],
                "next_cohort": "cohort-01-mvp20",
            }
            after_close.DailyUpdateWorker = FakeWorker
            after_close.collect_admitted_basic_metrics = collect_metrics
            after_close.publish_desktop_monitoring_status = lambda outcome: outcome
            after_close.publish_desktop_monitoring_market = lambda outcome: outcome
            after_close.publish_desktop_retained_history = lambda outcome: outcome
            after_close.publish_desktop_research_evidence = lambda outcome: outcome
            after_close.publish_desktop_runtime_metric_coverage = lambda outcome: outcome
            after_close.publish_desktop_runtime_metric_observations = lambda outcome: outcome
            after_close.publish_desktop_retained_metric_observations = lambda outcome: outcome
            result = after_close.execute(now=self._friday_after_close())
        finally:
            after_close.DailyUpdateWorker = original_worker
            after_close.publish_desktop_monitoring_status = original_status
            after_close.publish_desktop_monitoring_market = original_market
            after_close.publish_desktop_retained_history = original_history
            after_close.publish_desktop_research_evidence = original_research
            after_close.publish_desktop_runtime_metric_coverage = original_metrics
            after_close.publish_desktop_runtime_metric_observations = original_runtime_metric_observations
            after_close.publish_desktop_retained_metric_observations = original_retained_observations

        self.assertEqual(calls, [active_codes])
        self.assertEqual(metric_price_scopes, [active_codes])
        self.assertEqual(result["active_route_count"], 5)
        self.assertTrue(result["monitoring_only"])
        self.assertEqual(result["formal_valuation"], "disabled")
        self.assertEqual(result["basic_metrics_monitoring"], "restricted")
        self.assertEqual(result["basic_metrics_error_code"], "license_unverified")
        self.assertEqual(result["basic_metrics_attempt_count"], 1)

    def test_entrypoint_keeps_weekend_outside_schedule_and_never_resolves_scope(self) -> None:
        def unexpected_resolve():
            raise AssertionError("weekend gate must run before route resolution")

        after_close.resolve = unexpected_resolve
        self.assertEqual(
            after_close.execute(now=datetime(2026, 8, 16, 9, 0, tzinfo=timezone.utc)),
            {
                "status": "restricted",
                "error_code": "non_business_day_local",
                "monitoring_only": True,
                "formal_valuation": "disabled",
                "active_codes": [],
                "active_route_count": 0,
            },
        )

    def test_market_publication_is_independent_from_monitoring_outcome(self) -> None:
        outcome = {"status": "success", "success_count": 1, "fail_count": 0}
        self.assertEqual(
            after_close.publish_desktop_monitoring_market(outcome, writer=lambda: None)["desktop_market_snapshot"],
            "written",
        )
        self.assertEqual(outcome["status"], "success")

        blocked = {"status": "restricted", "success_count": 0, "fail_count": 0}

        def unavailable() -> None:
            raise OSError("projection unavailable")

        self.assertEqual(
            after_close.publish_desktop_monitoring_market(blocked, writer=unavailable)["desktop_market_snapshot"],
            "unavailable",
        )
        self.assertEqual(blocked["status"], "restricted")

    def test_research_evidence_publication_never_changes_monitoring_outcome(self) -> None:
        outcome = {"status": "success", "success_count": 1, "fail_count": 0}
        self.assertEqual(
            after_close.publish_desktop_research_evidence(outcome, writer=lambda: None)["desktop_research_evidence_snapshot"],
            "written",
        )
        self.assertEqual(outcome["status"], "success")

        unavailable = {"status": "restricted", "success_count": 0, "fail_count": 0}
        self.assertEqual(
            after_close.publish_desktop_research_evidence(
                unavailable,
                writer=lambda: (_ for _ in ()).throw(ValueError("evidence unavailable")),
            )["desktop_research_evidence_snapshot"],
            "unavailable",
        )
        self.assertEqual(unavailable["status"], "restricted")

    def test_retained_history_publication_is_local_and_never_changes_monitoring_outcome(self) -> None:
        outcome = {"status": "success", "success_count": 1, "fail_count": 0}
        result = after_close.publish_desktop_retained_history(
            outcome,
            coverage_exporter=lambda: (2, 100),
            catalog_history_exporter=lambda: (2, 100, 20),
            metric_coverage_exporter=lambda: (2, 200),
        )
        self.assertEqual(result["desktop_history_coverage_snapshot"], "written")
        self.assertEqual(result["desktop_catalog_history_snapshot"], "written")
        self.assertEqual(result["desktop_metric_coverage_snapshot"], "written")
        self.assertEqual(result["status"], "success")

        unavailable = {"status": "restricted", "success_count": 0, "fail_count": 0}
        result = after_close.publish_desktop_retained_history(
            unavailable,
            coverage_exporter=lambda: (_ for _ in ()).throw(OSError("coverage unavailable")),
            catalog_history_exporter=lambda: (_ for _ in ()).throw(ValueError("history unavailable")),
            metric_coverage_exporter=lambda: (_ for _ in ()).throw(ValueError("metrics unavailable")),
        )
        self.assertEqual(result["desktop_history_coverage_snapshot"], "unavailable")
        self.assertEqual(result["desktop_catalog_history_snapshot"], "unavailable")
        self.assertEqual(result["desktop_metric_coverage_snapshot"], "unavailable")
        self.assertEqual(result["status"], "restricted")

    def test_runtime_metric_publication_never_changes_monitoring_outcome(self) -> None:
        outcome = {"status": "success", "success_count": 1, "fail_count": 0}
        self.assertEqual(
            after_close.publish_desktop_runtime_metric_coverage(outcome, writer=lambda: None)["desktop_runtime_metric_coverage"],
            "written",
        )
        self.assertEqual(outcome["status"], "success")

        unavailable = {"status": "restricted", "success_count": 0, "fail_count": 0}
        self.assertEqual(
            after_close.publish_desktop_runtime_metric_coverage(
                unavailable,
                writer=lambda: (_ for _ in ()).throw(ValueError("coverage unavailable")),
            )["desktop_runtime_metric_coverage"],
            "unavailable",
        )
        self.assertEqual(unavailable["status"], "restricted")

    def test_retained_metric_observation_publication_never_changes_monitoring_outcome(self) -> None:
        outcome = {"status": "success", "success_count": 1, "fail_count": 0}
        self.assertEqual(
            after_close.publish_desktop_retained_metric_observations(outcome, writer=lambda: None)["desktop_retained_metric_observation_snapshot"],
            "written",
        )
        self.assertEqual(outcome["status"], "success")

        unavailable = {"status": "restricted", "success_count": 0, "fail_count": 0}
        self.assertEqual(
            after_close.publish_desktop_retained_metric_observations(
                unavailable,
                writer=lambda: (_ for _ in ()).throw(ValueError("retained observations unavailable")),
            )["desktop_retained_metric_observation_snapshot"],
            "unavailable",
        )
        self.assertEqual(unavailable["status"], "restricted")

    def test_execute_cli_returns_nonzero_when_automatic_monitoring_is_not_complete(self) -> None:
        with patch.object(after_close, "execute", return_value={"status": "success", "success_count": 5, "fail_count": 0, "basic_metrics_monitoring": "partial"}):
            self.assertEqual(after_close.main(["--execute", "--acknowledge-monitoring-only"]), 1)
        with patch.object(after_close, "execute", return_value={"status": "blocked", "error_code": "first5_scope_incomplete"}):
            self.assertEqual(after_close.main(["--execute", "--acknowledge-monitoring-only"]), 1)
        with patch.object(after_close, "execute", return_value={"status": "success", "success_count": 5, "fail_count": 0}):
            self.assertEqual(after_close.main(["--execute", "--acknowledge-monitoring-only"]), 0)
        with patch.object(after_close, "execute", return_value={"status": "success", "active_route_count": 5, "success_count": 1, "fail_count": 0}):
            self.assertEqual(after_close.main(["--execute", "--acknowledge-monitoring-only"]), 1)
        with patch.object(after_close, "execute", return_value={"status": "success", "automatic_backfill_pending": True}):
            self.assertEqual(after_close.main(["--execute", "--acknowledge-monitoring-only"]), 1)

if __name__ == "__main__":
    unittest.main()
