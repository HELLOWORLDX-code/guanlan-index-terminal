"""Offline tests for the one-time audit-closing candidate-20 runner."""
from __future__ import annotations

import io
import sqlite3
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tools import run_authorized_candidate_cohort as candidate


MONDAY_AFTER_CLOSE = datetime(2026, 8, 17, 9, 0, tzinfo=timezone.utc)
COHORT_CODES = [f"00000{index}.CSI" for index in range(1, 21)]
NEXT60_CODES = [f"0001{index:02d}.CSI" for index in range(60)]


def ready(predecessor_audit_trade_date: str = "20260814") -> dict[str, object]:
    return {"status": "ready", "predecessor_audit_trade_date": predecessor_audit_trade_date}


class _Worker:
    def __init__(self, outcome: dict[str, object]) -> None:
        self.outcome = outcome
        self.calls: list[tuple[tuple[object, ...], dict[str, object]]] = []

    def run_retry_cycle(self, *_args: object, **_kwargs: object) -> dict[str, object]:
        self.calls.append((_args, _kwargs))
        return dict(self.outcome)


class _BackfillWorker:
    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.calls: list[tuple[tuple[object, ...], dict[str, object]]] = []

    def run_once(self, *args: object, **kwargs: object) -> dict[str, object]:
        self.calls.append((args, kwargs))
        return {"status": "partial", "success_count": 1, "fail_count": 1}


class LaggedHistoryRecoveryTests(unittest.TestCase):
    def _database(self, directory: str) -> Path:
        path = Path(directory) / "history.db"
        connection = sqlite3.connect(path)
        try:
            connection.executescript(
                "CREATE TABLE daily_research_calendar ("
                "exchange TEXT, calendar_date TEXT, is_open INTEGER);"
                "CREATE TABLE index_daily ("
                "code TEXT, trade_date TEXT, quality_status TEXT);"
                "CREATE TABLE daily_update_batches (batch_id TEXT,mode TEXT);"
                "CREATE TABLE daily_update_items (batch_id TEXT,code TEXT,target_trade_date TEXT,attempt_count INTEGER,updated_at TEXT,error_code TEXT);"
            )
            connection.executemany(
                "INSERT INTO daily_research_calendar VALUES ('SSE', ?, ?)",
                [("2026-08-14", 1), ("2026-08-15", 0), ("2026-08-17", 1)],
            )
            connection.executemany(
                "INSERT INTO index_daily VALUES (?, ?, 'accepted')",
                [("A.CSI", "20260814"), ("A.CSI", "20260817"), ("B.CSI", "20260817")],
            )
            connection.commit()
        finally:
            connection.close()
        return path

    def test_selects_earliest_open_day_and_only_missing_routes(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            worker = _BackfillWorker(self._database(directory))
            result = candidate.recover_one_lagged_history_day(
                worker, ["A.CSI", "B.CSI"], MONDAY_AFTER_CLOSE
            )
        self.assertEqual("20260814", result["target_trade_date"])
        self.assertEqual(["B.CSI"], result["requested_codes"])
        self.assertEqual([(("20260814", ["B.CSI"]), {
            "mode": candidate.AUTOMATIC_BACKFILL_MODE, "retry_delay_minutes": None,
        })], worker.calls)
        self.assertEqual("partial", result["status"])

    def test_closed_day_is_never_selected(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = self._database(directory)
            connection = sqlite3.connect(path)
            try:
                connection.execute(
                    "INSERT INTO index_daily VALUES ('B.CSI', '20260814', 'accepted')"
                )
                connection.commit()
            finally:
                connection.close()
            worker = _BackfillWorker(path)
            result = candidate.recover_one_lagged_history_day(
                worker, ["A.CSI", "B.CSI"], MONDAY_AFTER_CLOSE
            )
        self.assertEqual("not_needed", result["status"])
        self.assertEqual([], worker.calls)

    def test_worker_without_single_batch_api_does_not_recover(self) -> None:
        self.assertIsNone(candidate.recover_one_lagged_history_day(
            _Worker({}), ["A.CSI"], MONDAY_AFTER_CLOSE
        ))

    def test_database_error_is_fail_closed(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            worker = _BackfillWorker(Path(directory) / "missing.db")
            result = candidate.recover_one_lagged_history_day(
                worker, ["A.CSI"], MONDAY_AFTER_CLOSE
            )
        self.assertEqual(
            {"status": "unavailable", "error_code": "lagged_history_plan_unavailable"}, result
        )


class CandidateCohortTests(unittest.TestCase):
    def setUp(self) -> None:
        self._original_research_evidence_publisher = candidate.publish_desktop_research_evidence
        self._original_history_publisher = candidate.publish_desktop_retained_history
        self._original_runtime_metric_publisher = candidate.publish_desktop_runtime_metric_coverage
        self.research_evidence_publications = 0
        self.history_publications = 0
        self.runtime_metric_publications = 0

        def publish_without_runtime_access(outcome: dict[str, object]) -> dict[str, object]:
            self.research_evidence_publications += 1
            return outcome

        candidate.publish_desktop_research_evidence = publish_without_runtime_access

        def publish_history_without_runtime_access(outcome: dict[str, object]) -> dict[str, object]:
            self.history_publications += 1
            return outcome

        candidate.publish_desktop_retained_history = publish_history_without_runtime_access

        def publish_metric_without_runtime_access(outcome: dict[str, object]) -> dict[str, object]:
            self.runtime_metric_publications += 1
            return outcome

        candidate.publish_desktop_runtime_metric_coverage = publish_metric_without_runtime_access

    def tearDown(self) -> None:
        candidate.publish_desktop_research_evidence = self._original_research_evidence_publisher
        candidate.publish_desktop_retained_history = self._original_history_publisher
        candidate.publish_desktop_runtime_metric_coverage = self._original_runtime_metric_publisher

    def test_weekend_is_restricted_before_readiness_or_worker(self) -> None:
        with patch.object(candidate.rollout, "verify", side_effect=AssertionError("verify must not run")), patch.object(
            candidate, "DailyUpdateWorker", side_effect=AssertionError("worker must not run")
        ):
            result = candidate.execute(datetime(2026, 8, 16, 9, 0, tzinfo=timezone.utc))
        self.assertEqual(result["status"], "restricted")
        self.assertEqual(result["error_code"], "non_business_day_local")

    def test_clean_success_writes_same_batch_audit_and_keeps_formal_disabled(self) -> None:
        outcome = {"status": "success", "success_count": 20, "fail_count": 0, "batch_id": "candidate20-batch-1"}
        audit = {
            "schema": "guanlan-monitoring-cohort-audit-v2", "cohort_id": candidate.COHORT_ID,
            "batch_id": "candidate20-batch-1", "trade_date": "20260817", "status": "pass", "error_code": "",
            "exit_code": 0, "completed_at": "2026-08-17T09:00:00Z", "monitoring_only": True,
            "formal_valuation": "disabled", "route_count": 20, "receipt_count": 20, "evidence_digest": "a" * 64,
        }
        with patch.object(candidate.rollout, "verify", return_value=ready()), patch.object(
            candidate.rollout, "load_plan", return_value=({candidate.COHORT_ID: COHORT_CODES}, "")
        ), patch.object(candidate.rollout, "cohort_audit_pass", return_value=(False, "missing")), patch.object(candidate, "DailyUpdateWorker", return_value=_Worker(outcome)), patch.object(
            candidate.cohort_audit, "audit", return_value=audit
        ) as run_audit, patch.object(candidate.cohort_audit, "_atomic_write") as write_audit, patch.object(
            candidate, "publish_desktop_monitoring_status", side_effect=lambda value: value
        ), patch.object(candidate, "publish_desktop_monitoring_market", side_effect=lambda value: value):
            result = candidate.execute(MONDAY_AFTER_CLOSE)
        self.assertEqual(result["status"], "success")
        self.assertEqual(result["cohort_audit_status"], "pass")
        self.assertEqual(result["formal_valuation"], "disabled")
        run_audit.assert_called_once_with(candidate.COHORT_ID, "candidate20-batch-1", now=MONDAY_AFTER_CLOSE)
        write_audit.assert_called_once()
        self.assertEqual(self.research_evidence_publications, 1)
        self.assertEqual(self.history_publications, 1)
        self.assertEqual(self.runtime_metric_publications, 1)

    def test_partial_or_invalid_batch_never_attempts_audit(self) -> None:
        outcome = {"status": "partial", "success_count": 19, "fail_count": 1, "batch_id": "candidate20-batch-2"}
        with patch.object(candidate.rollout, "verify", return_value=ready()), patch.object(
            candidate.rollout, "load_plan", return_value=({candidate.COHORT_ID: COHORT_CODES}, "")
        ), patch.object(candidate.rollout, "cohort_audit_pass", return_value=(False, "missing")), patch.object(candidate, "DailyUpdateWorker", return_value=_Worker(outcome)), patch.object(
            candidate.cohort_audit, "audit", side_effect=AssertionError("audit must not run")
        ), patch.object(candidate, "publish_desktop_monitoring_status", side_effect=lambda value: value), patch.object(
            candidate, "publish_desktop_monitoring_market", side_effect=lambda value: value):
            result = candidate.execute(MONDAY_AFTER_CLOSE)
        self.assertEqual(result["status"], "partial")
        self.assertEqual(result["cohort_audit_status"], "not_attempted")
        self.assertEqual(result["formal_valuation"], "disabled")
        self.assertEqual(self.research_evidence_publications, 1)
        self.assertEqual(self.history_publications, 1)
        self.assertEqual(self.runtime_metric_publications, 1)

    def test_historical_recovery_is_reported_without_promoting_current_batch(self) -> None:
        outcome = {"status": "partial", "success_count": 19, "fail_count": 1,
                   "batch_id": "candidate20-current-partial"}
        recovery = {"status": "success", "target_trade_date": "20260814",
                    "requested_codes": [COHORT_CODES[-1]], "result": {"status": "success"}}
        worker = _Worker(outcome)
        worker.run_once = lambda *_args, **_kwargs: {"status": "success"}
        with patch.object(candidate.rollout, "verify", return_value=ready()), patch.object(
            candidate.rollout, "load_plan", return_value=({candidate.COHORT_ID: COHORT_CODES}, "")
        ), patch.object(candidate.rollout, "cohort_audit_pass", return_value=(False, "missing")), patch.object(
            candidate, "DailyUpdateWorker", return_value=worker
        ), patch.object(candidate, "recover_one_lagged_history_day", return_value=recovery) as recover, patch.object(
            candidate.cohort_audit, "audit", side_effect=AssertionError("audit must not run")
        ), patch.object(candidate, "publish_desktop_monitoring_status", side_effect=lambda value: value), patch.object(
            candidate, "publish_desktop_monitoring_market", side_effect=lambda value: value):
            result = candidate.execute(MONDAY_AFTER_CLOSE)
        self.assertEqual("partial", result["status"])
        self.assertEqual("not_attempted", result["cohort_audit_status"])
        self.assertEqual(recovery, result["historical_backfill"])
        recover.assert_called_once_with(worker, COHORT_CODES, MONDAY_AFTER_CLOSE)

    def test_successful_retry_subset_cannot_report_cohort_success(self) -> None:
        for count, batch_id in ((3, "retry-subset-batch"), (20, "")):
            with self.subTest(count=count, batch=batch_id):
                outcome = {"status": "success", "success_count": count, "fail_count": 0, "batch_id": batch_id}
                with patch.object(candidate.rollout, "verify", return_value=ready()), patch.object(
                    candidate.rollout, "load_plan", return_value=({candidate.COHORT_ID: COHORT_CODES}, "")
                ), patch.object(candidate.rollout, "cohort_audit_pass", return_value=(False, "missing")), patch.object(
                    candidate, "DailyUpdateWorker", return_value=_Worker(outcome)
                ), patch.object(candidate.cohort_audit, "audit") as audit, patch.object(
                    candidate, "publish_desktop_monitoring_status", side_effect=lambda value: value
                ), patch.object(candidate, "publish_desktop_monitoring_market", side_effect=lambda value: value):
                    result = candidate.execute(MONDAY_AFTER_CLOSE)
                self.assertEqual("blocked", result["status"])
                self.assertEqual("cohort_batch_incomplete_for_audit", result["error_code"])
                self.assertEqual("not_attempted", result["cohort_audit_status"])
                self.assertEqual("disabled", result["formal_valuation"])
                audit.assert_not_called()

    def test_failed_independent_audit_never_becomes_an_expansion_pass(self) -> None:
        outcome = {"status": "success", "success_count": 20, "fail_count": 0, "batch_id": "candidate20-batch-3"}
        audit = {
            "schema": "guanlan-monitoring-cohort-audit-v2", "cohort_id": candidate.COHORT_ID,
            "batch_id": "candidate20-batch-3", "trade_date": "20260817", "status": "fail",
            "error_code": "cohort_receipt_or_identity_mismatch", "exit_code": 1,
            "completed_at": "2026-08-17T09:00:00Z", "monitoring_only": True,
            "formal_valuation": "disabled", "route_count": 20, "receipt_count": 0, "evidence_digest": "b" * 64,
        }
        with patch.object(candidate.rollout, "verify", return_value=ready()), patch.object(
            candidate.rollout, "load_plan", return_value=({candidate.COHORT_ID: COHORT_CODES}, "")
        ), patch.object(candidate.rollout, "cohort_audit_pass", return_value=(False, "missing")), patch.object(candidate, "DailyUpdateWorker", return_value=_Worker(outcome)), patch.object(
            candidate.cohort_audit, "audit", return_value=audit
        ), patch.object(candidate.cohort_audit, "_atomic_write") as write_audit, patch.object(
            candidate, "publish_desktop_monitoring_status", side_effect=lambda value: value
        ), patch.object(candidate, "publish_desktop_monitoring_market", side_effect=lambda value: value):
            result = candidate.execute(MONDAY_AFTER_CLOSE)
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(result["error_code"], "cohort_audit_failed")
        self.assertEqual(result["cohort_audit_status"], "fail")
        self.assertEqual(result["cohort_audit_error_code"], "cohort_receipt_or_identity_mismatch")
        self.assertEqual(result["formal_valuation"], "disabled")
        write_audit.assert_called_once()
        self.assertEqual(self.research_evidence_publications, 1)
        self.assertEqual(self.history_publications, 1)
        self.assertEqual(self.runtime_metric_publications, 1)

    def test_cli_returns_nonzero_for_every_non_clean_cohort_outcome(self) -> None:
        for status, expected_exit in (("success", 0), ("partial", 1), ("restricted", 1), ("blocked", 1), ("locked", 1)):
            with self.subTest(status=status), patch.object(candidate, "execute", return_value={"status": status}), patch("sys.stdout", new=io.StringIO()):
                self.assertEqual(
                    candidate.main(["--cohort", candidate.COHORT_ID, "--execute", "--acknowledge-monitoring-only"]),
                    expected_exit,
                )

    def test_later_signed_cohort_uses_its_own_route_count_and_audit_identity(self) -> None:
        cohort_id = "cohort-02-next60"
        outcome = {"status": "success", "success_count": 60, "fail_count": 0, "batch_id": "candidate60-batch-1"}
        worker_instance = _Worker(outcome)
        audit = {
            "schema": "guanlan-monitoring-cohort-audit-v2", "cohort_id": cohort_id,
            "batch_id": "candidate60-batch-1", "trade_date": "20260817", "status": "pass", "error_code": "",
            "exit_code": 0, "completed_at": "2026-08-17T09:00:00Z", "monitoring_only": True,
            "formal_valuation": "disabled", "route_count": 60, "receipt_count": 60, "evidence_digest": "c" * 64,
        }
        with patch.object(candidate.rollout, "verify", return_value=ready("20260816")) as verify, patch.object(
            candidate.rollout, "load_plan", return_value=({cohort_id: NEXT60_CODES}, "")
        ), patch.object(candidate.rollout, "cohort_audit_pass", return_value=(False, "missing")), patch.object(
            candidate, "_existing_retry_state", return_value=None
        ), patch.object(candidate, "DailyUpdateWorker", return_value=worker_instance), patch.object(
            candidate.cohort_audit, "audit_retry_chain_cohort", return_value=audit
        ) as run_audit, patch.object(candidate.cohort_audit, "_atomic_write"), patch(
            'tools.cohort_projection.finalize', side_effect=lambda outcome, audit, now: dict(outcome, status='success')
        ), patch.object(
            candidate, "publish_desktop_monitoring_status", side_effect=lambda value: value
        ), patch.object(candidate, "publish_desktop_monitoring_market", side_effect=lambda value: value):
            result = candidate.execute(MONDAY_AFTER_CLOSE, cohort_id)
        self.assertEqual(result["status"], "success")
        verify.assert_called_once_with(cohort_id)
        self.assertEqual(worker_instance.calls, [( 
            ("20260817",), {"codes": NEXT60_CODES, "mode": "monitoring-cohort-02-next60"}
        )])
        run_audit.assert_called_once_with(cohort_id, ["candidate60-batch-1"], now=MONDAY_AFTER_CLOSE)

    def test_later_cohort_recovery_requests_only_missing_routes_and_composite_audits(self) -> None:
        cohort_id = "cohort-02-next60"
        pending = NEXT60_CODES[25:]
        recovery = {
            "status": "incomplete", "trade_date": "20260817",
            "batch_ids": ["old-1", "old-2"],
            "receipt_rows": [{"canonical_code": code} for code in NEXT60_CODES[:25]],
            "pending_codes": pending,
        }
        outcome = {"status": "success", "success_count": 35, "fail_count": 0,
                   "batch_id": "new-1", "retry_batch_ids": ["new-1"]}
        worker = _Worker(outcome)
        audit = {
            "schema": "guanlan-monitoring-cohort-audit-v5", "cohort_id": cohort_id,
            "batch_ids": ["old-1", "old-2", "new-1"], "trade_date": "20260817",
            "status": "pass", "error_code": "", "exit_code": 0,
            "completed_at": "2026-08-17T09:00:00Z", "monitoring_only": True,
            "formal_valuation": "disabled", "route_count": 60, "receipt_count": 60,
            "evidence_digest": "e" * 64,
        }
        with patch.object(candidate.rollout, "verify", return_value=ready("20260814")), patch.object(
            candidate.rollout, "load_plan", return_value=({cohort_id: NEXT60_CODES}, "")
        ), patch.object(candidate.rollout, "cohort_audit_pass", return_value=(False, "missing")), patch.object(
            candidate, "_existing_retry_state", return_value=recovery
        ), patch.object(candidate, "DailyUpdateWorker", return_value=worker), patch.object(
            candidate.cohort_audit, "audit_retry_chain_cohort", return_value=audit
        ) as run_audit, patch.object(candidate.cohort_audit, "atomic_write_composite"), patch.object(
            candidate, "publish_desktop_monitoring_status", side_effect=lambda value: value
        ), patch.object(candidate, "publish_desktop_monitoring_market", side_effect=lambda value: value), patch(
            'tools.cohort_projection.finalize', side_effect=lambda outcome, audit, now: dict(outcome, status='success')
        ) as finalize, patch.object(candidate, 'recover_one_lagged_history_day', return_value={'status':'not_needed'}) as history:
            result = candidate.execute(MONDAY_AFTER_CLOSE, cohort_id)
        self.assertEqual(worker.calls, [(('20260817',), {
            'codes': pending, 'mode': 'monitoring-cohort-02-next60'
        })])
        run_audit.assert_called_once_with(
            cohort_id, ["old-1", "old-2", "new-1"], now=MONDAY_AFTER_CLOSE
        )
        self.assertEqual('success', result['status'])
        self.assertTrue(result['cohort_recovery'])
        self.assertEqual(25, result['cohort_recovered_route_count'])
        finalize.assert_called_once()
        # Today's pending subset is 35, but the authorized historical scope
        # remains all 60. Current success must not hide earlier missing days.
        history.assert_called_once_with(worker, NEXT60_CODES, MONDAY_AFTER_CLOSE)

    def test_completed_cohort_is_not_repeated(self) -> None:
        with patch.object(candidate.rollout, "verify", return_value=ready()), patch.object(
            candidate.rollout, "cohort_audit_pass", return_value=(True, "20260814")
        ), patch.object(candidate, "DailyUpdateWorker", side_effect=AssertionError("worker must not run")):
            result = candidate.execute(MONDAY_AFTER_CLOSE)
        self.assertEqual(result["status"], "restricted")
        self.assertEqual(result["error_code"], "cohort_already_audited")

    def test_same_day_predecessor_audit_never_cascades_to_later_cohort(self) -> None:
        cohort_id = "cohort-02-next60"
        with patch.object(candidate.rollout, "verify", return_value=ready("20260817")), patch.object(
            candidate.rollout, "cohort_audit_pass", return_value=(False, "missing")
        ), patch.object(candidate.rollout, "load_plan", return_value=({cohort_id: NEXT60_CODES}, "")), patch.object(
            candidate, "_existing_retry_state", return_value=None
        ), patch.object(candidate, "DailyUpdateWorker", side_effect=AssertionError("worker must not run")):
            result = candidate.execute(MONDAY_AFTER_CLOSE, cohort_id)
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(result["error_code"], "predecessor_audit_not_prior_trade_date")

    def test_overlapping_mvp20_appends_only_new_routes_after_same_date_first5_audit(self) -> None:
        cohort_id = "cohort-01-mvp20"
        cohort_codes = list(candidate.FIRST_FIVE[:4]) + [f"NEW{index:02d}.CSI" for index in range(16)]
        expansion_codes = cohort_codes[4:]
        outcome = {"status": "success", "success_count": 16, "fail_count": 0, "batch_id": "mvp20-expansion-batch"}
        worker_instance = _Worker(outcome)
        composite_audit = {
            "schema": "guanlan-monitoring-cohort-audit-v3", "cohort_id": cohort_id,
            "batch_ids": ["first5-scheduled-batch", "mvp20-expansion-batch"], "trade_date": "20260817",
            "status": "pass", "error_code": "", "exit_code": 0, "completed_at": "2026-08-17T09:00:00Z",
            "monitoring_only": True, "formal_valuation": "disabled", "route_count": 20,
            "receipt_count": 20, "evidence_digest": "d" * 64,
        }
        with patch.object(candidate.rollout, "verify", return_value=ready("20260817")), patch.object(
            candidate.rollout, "load_plan", return_value=({cohort_id: cohort_codes}, "")
        ), patch.object(candidate.rollout, "cohort_audit_pass", return_value=(False, "missing")), patch.object(
            candidate.rollout, "latest_first5_pass", return_value=(True, "20260817")
        ), patch("tools.audit_first5_monitoring_batch.latest_scheduled_batch_id", return_value="first5-scheduled-batch"), patch.object(
            candidate, "DailyUpdateWorker", return_value=worker_instance
        ), patch.object(candidate.cohort_audit, "audit_first_cohort_expansion", return_value=composite_audit) as audit, patch.object(
            candidate.cohort_audit, "atomic_write_composite"
        ) as write_audit, patch.object(candidate, "publish_desktop_monitoring_status", side_effect=lambda value: value), patch.object(
            candidate, "publish_desktop_monitoring_market", side_effect=lambda value: value):
            result = candidate.execute(MONDAY_AFTER_CLOSE, cohort_id)
        self.assertEqual(worker_instance.calls, [
            (("20260817",), {"codes": expansion_codes, "mode": "monitoring-cohort-01-mvp20-expansion"})
        ])
        audit.assert_called_once_with(cohort_id, "first5-scheduled-batch", "mvp20-expansion-batch", now=MONDAY_AFTER_CLOSE)
        write_audit.assert_called_once()
        self.assertEqual(result["status"], "success")
        self.assertEqual(result["cohort_established_route_count"], 4)
        self.assertEqual(result["cohort_expansion_route_count"], 16)

    def test_overlapping_mvp20_does_not_start_before_current_first5_audit(self) -> None:
        cohort_codes = list(candidate.FIRST_FIVE[:4]) + [f"NEW{index:02d}.CSI" for index in range(16)]
        with patch.object(candidate.rollout, "verify", return_value=ready("20260814")), patch.object(
            candidate.rollout, "load_plan", return_value=({candidate.COHORT_ID: cohort_codes}, "")
        ), patch.object(candidate.rollout, "cohort_audit_pass", return_value=(False, "missing")), patch.object(
            candidate.rollout, "latest_first5_pass", return_value=(False, "first5_e2e_audit_missing_or_not_passed")
        ), patch.object(candidate, "DailyUpdateWorker", side_effect=AssertionError("worker must not run")):
            result = candidate.execute(MONDAY_AFTER_CLOSE)
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(result["error_code"], "same_date_first5_audit_missing_or_not_passed")

    def test_execution_trace_uses_retry_finalizer_not_single_batch_audit(self) -> None:
        cohort_codes = list(candidate.FIRST_FIVE[:4]) + [f"NEW{index:02d}.CSI" for index in range(16)]
        outcome = dict(status='success', success_count=3, fail_count=0, batch_id='last', retry_batch_ids=['first', 'last'])
        with patch.object(candidate.rollout, 'verify', return_value=ready('20260817')), \
             patch.object(candidate.rollout, 'load_plan', return_value=({candidate.COHORT_ID: cohort_codes}, '')), \
             patch.object(candidate.rollout, 'cohort_audit_pass', return_value=(False, 'missing')), \
             patch.object(candidate.rollout, 'latest_first5_pass', return_value=(True, '20260817')), \
             patch('tools.audit_first5_monitoring_batch.latest_scheduled_batch_id', return_value='scheduled'), \
             patch.object(candidate, 'DailyUpdateWorker', return_value=_Worker(outcome)), \
             patch('tools.finalize_retry_cohort.finalize_retry_cohort', side_effect=lambda o, *args: dict(o, cohort_audit_status='pass')) as finalize, \
             patch.object(candidate, 'publish_desktop_monitoring_status', side_effect=lambda o: o), \
             patch.object(candidate, 'publish_desktop_monitoring_market', side_effect=lambda o: o), \
             patch.object(candidate.cohort_audit, 'audit_first_cohort_expansion', side_effect=AssertionError('single batch audit forbidden')):
            result = candidate.execute(MONDAY_AFTER_CLOSE)
        self.assertEqual(result['cohort_audit_status'], 'pass')
        self.assertEqual(finalize.call_args.args[1:], ('scheduled', '20260817'))
        self.assertEqual(finalize.call_args.args[0]['retry_batch_ids'], ['first', 'last'])

    def test_unknown_cohort_is_restricted_before_window_or_worker(self) -> None:
        with patch.object(candidate.rollout, "verify", side_effect=AssertionError("verify must not run")), patch.object(
            candidate, "DailyUpdateWorker", side_effect=AssertionError("worker must not run")
        ):
            result = candidate.execute(MONDAY_AFTER_CLOSE, "cohort-unknown")
        self.assertEqual(result["status"], "restricted")
        self.assertEqual(result["error_code"], "cohort_not_authorized")


# These cases verify the legacy authorized-cohort contract. The separate
# test_collection_* suite exercises active, revoked and tampered v2 policies.
# Never let a real installed policy/date alter these deterministic fixtures.
def setUpModule():
    import production_adapters
    policy = patch.object(production_adapters, "active_policy", return_value=None)
    policy.start()
    unittest.addModuleCleanup(policy.stop)


if __name__ == "__main__":
    unittest.main()
