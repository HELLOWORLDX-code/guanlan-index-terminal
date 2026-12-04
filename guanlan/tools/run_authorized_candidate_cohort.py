"""One-time, audit-closing runner for an explicitly authorised monitoring cohort.

This entry point exists for a cohort's first monitored batch only.  It shares
the standard after-close gate, writes monitoring rows through the existing
worker, and then audits the *same* batch before it can enlarge the normal
daily scope.  It never writes metrics or formal valuation results.
"""
from __future__ import annotations

import argparse
import json
import re
import sqlite3
import sys
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.tracked_monitoring_worker import TrackedMonitoringWorker as DailyUpdateWorker
from tools import audit_monitoring_rollout_cohort as cohort_audit
from tools import run_monitoring_rollout_cohort as rollout
from tools.run_authorized_after_close_monitoring import (
    CHINA_STANDARD_TIME,
    after_close_window,
    publish_desktop_retained_history,
    publish_desktop_monitoring_market,
    publish_desktop_monitoring_status,
    publish_desktop_research_evidence,
    publish_desktop_runtime_metric_coverage,
)
from tools.resolve_authorized_monitoring_schedule import FIRST_FIVE
from guanlan_update_worker import AUTOMATIC_BACKFILL_MODE, MANUAL_BACKFILL_MODE


# Kept as the default for compatibility with the already-installed first
# candidate task.  The same verified runner may also be scheduled for later
# cohorts, but only after the immediate predecessor has an audit record.
COHORT_ID = "cohort-01-mvp20"
BATCH_ID = re.compile(r"^[A-Za-z0-9-]{1,96}$")
HISTORY_EMPTY_COOLDOWN = timedelta(hours=24)


def plan_lagged_history_day(database: Path, cohort_codes: list[str], now: datetime) -> dict[str, object]:
    """Read-only fair queue within the already-authorized cohort and 31 days.

    Actual worker items are the retry cursor. Unattempted pairs take priority
    over previously empty pairs, even once their cooldown has expired. No new
    scheduler, writable queue, source request or cohort admission is involved.
    """
    if not cohort_codes or len(cohort_codes) > 299 or len(cohort_codes) != len(set(cohort_codes)):
        raise ValueError('history_scope_invalid')
    if now.tzinfo is None:
        raise ValueError('history_clock_timezone_required')
    local = now.astimezone(CHINA_STANDARD_TIME)
    earliest = (local.date() - timedelta(days=31)).isoformat()
    latest = (local.date() - timedelta(days=1)).isoformat()
    with closing(sqlite3.connect(f"file:{Path(database).resolve().as_posix()}?mode=ro", uri=True)) as connection:
        connection.execute('PRAGMA query_only=ON')
        connection.execute('BEGIN')
        open_days = [str(row[0]).replace('-', '') for row in connection.execute(
            "SELECT calendar_date FROM daily_research_calendar WHERE exchange='SSE' AND is_open=1 AND calendar_date BETWEEN ? AND ? ORDER BY calendar_date", (earliest, latest))]
        placeholders = ','.join('?' for _ in cohort_codes)
        existing = {(str(r[0]), str(r[1])) for r in connection.execute(
            f"SELECT code,trade_date FROM index_daily WHERE quality_status='accepted' AND trade_date BETWEEN ? AND ? AND code IN ({placeholders})",
            (earliest.replace('-', ''), latest.replace('-', ''), *cohort_codes))}
        attempts, cooldown = {}, set()
        for code, day, count, updated, error in connection.execute(
            f"SELECT i.code,i.target_trade_date,i.attempt_count,i.updated_at,i.error_code FROM daily_update_items i JOIN daily_update_batches b ON b.batch_id=i.batch_id WHERE b.mode IN (?,?) AND i.target_trade_date BETWEEN ? AND ? AND i.code IN ({placeholders})",
            (AUTOMATIC_BACKFILL_MODE, MANUAL_BACKFILL_MODE, earliest.replace('-', ''), latest.replace('-', ''), *cohort_codes)):
            pair = (str(code), str(day))
            if type(count) is not int or count < 1:
                raise ValueError('history_attempt_record_invalid')
            attempted = datetime.fromisoformat(updated)
            if attempted.tzinfo is None:
                attempted = attempted.replace(tzinfo=CHINA_STANDARD_TIME)
            if attempted > local:
                raise ValueError('history_attempt_in_future')
            attempts[pair] = attempts.get(pair, 0) + count
            if error == 'provider_empty_response' and local-attempted < HISTORY_EMPTY_COOLDOWN:
                cooldown.add(pair)
        candidates = [(attempts.get((code, day), 0), day, code) for day in open_days for code in cohort_codes if (code, day) not in existing and (code, day) not in cooldown]
        if not candidates:
            missing = [(code, day) for day in open_days for code in cohort_codes if (code, day) not in existing]
            return {'status': 'deferred' if missing else 'not_needed', 'cooldown_pairs': len(missing)}
        least_attempts, target, _code = min(candidates)
        selected = {code for count, day, code in candidates if count == least_attempts and day == target}
        return {'status': 'ready', 'target_trade_date': target,
                'requested_codes': [code for code in cohort_codes if code in selected],
                'selection_policy': 'least_attempted_then_oldest', 'cooldown_pairs': len(cooldown)}


def recover_one_lagged_history_day(
    runner: object,
    cohort_codes: list[str],
    now: datetime,
) -> dict[str, object] | None:
    """Append at most one bounded historical day for lagging cohort routes.

    The current target remains failed/delayed when its source row is absent.
    This recovery is a separate ``automatic-backfill`` batch and therefore
    cannot make the cohort audit pass or relabel an older row as current.
    """
    run_once = getattr(runner, "run_once", None)
    if not callable(run_once) or not cohort_codes or len(cohort_codes) != len(set(cohort_codes)):
        return None
    database = getattr(runner, "db_path", cohort_audit.DATABASE)
    try:
        plan = plan_lagged_history_day(database, cohort_codes, now)
        if plan['status'] != 'ready':
            return plan
        result = run_once(plan['target_trade_date'], plan['requested_codes'],
                          mode=AUTOMATIC_BACKFILL_MODE, retry_delay_minutes=None)
        return {**plan,
                "status": str(result.get("status") or "blocked") if isinstance(result, dict) else "blocked",
                "result": dict(result) if isinstance(result, dict) else {"error_code": "runner_result_invalid"}}
    except (OSError, sqlite3.Error, ValueError):
        return {"status": "unavailable", "error_code": "lagged_history_plan_unavailable"}


def _existing_retry_state(cohort_id: str, cohort_codes: list[str], trade_date: str) -> dict[str, object] | None:
    """Resume only this trading day's immutable bootstrap chain.

    An older incomplete chain is retained evidence, not the target of every
    future scheduled invocation. Otherwise a permanently empty source on one
    old day prevents even the available routes from receiving newer closes.
    Old-day repair remains separate and cannot supply today's audit rows.
    """
    if cohort_id == "cohort-01-mvp20":
        return None
    if not isinstance(trade_date, str) or not re.fullmatch(r"[0-9]{8}", trade_date):
        return {"status": "fail", "error_code": "cohort_recovery_date_invalid"}
    from tools.monitoring_retry_chain import inspect_chain

    mode = f"monitoring-{cohort_id}"
    try:
        connection = sqlite3.connect(
            f"file:{cohort_audit.DATABASE.resolve().as_posix()}?mode=ro", uri=True
        )
        try:
            batch_ids = [row[0] for row in connection.execute(
                "SELECT batch_id FROM daily_update_batches WHERE mode=? AND target_trade_date=? "
                "ORDER BY started_at,batch_id", (mode, trade_date),
            )]
            if batch_ids:
                # A malformed *current* chain cannot be replaced by a new
                # batch or silently considered absent.
                return inspect_chain(
                    connection, batch_ids, cohort_codes, mode, require_complete=False
                )
        finally:
            connection.close()
    except sqlite3.Error:
        return {"status": "fail", "error_code": "cohort_recovery_database_unavailable"}
    return None


def execute(now: datetime | None = None, cohort_id: str = COHORT_ID) -> dict[str, object]:
    """Run exactly the authorised candidate cohort and close its audit.

    Any non-clean worker outcome leaves the cohort unaudited.  A failed audit
    is recorded as evidence, but it never becomes a pass and never changes the
    formal-valuation boundary.
    """
    if cohort_id not in rollout.EXPECTED_COHORT_COUNTS:
        return {
            "status": "restricted",
            "error_code": "cohort_not_authorized",
            "cohort_id": cohort_id,
            "monitoring_only": True,
            "formal_valuation": "disabled",
        }

    in_window, error_code = after_close_window(now)
    if not in_window:
        return {
            "status": "restricted",
            "error_code": error_code,
            "cohort_id": cohort_id,
            "monitoring_only": True,
            "formal_valuation": "disabled",
        }

    ready = rollout.verify(cohort_id)
    if ready.get("status") != "ready":
        return {
            "status": str(ready.get("status", "restricted")),
            "error_code": str(ready.get("error_code", "cohort_not_ready")),
            "cohort_id": cohort_id,
            "monitoring_only": True,
            "formal_valuation": "disabled",
        }

    # A bootstrap cohort is strictly one-time.  After its receipt-bound audit
    # passes, the normal daily resolver owns that route set; repeating this
    # runner would create needless duplicate monitoring attempts.
    already_audited, _audit_trade_date = rollout.cohort_audit_pass(cohort_id)
    if already_audited:
        return {
            "status": "restricted",
            "error_code": "cohort_already_audited",
            "cohort_id": cohort_id,
            "monitoring_only": True,
            "formal_valuation": "disabled",
        }

    cohorts, error_code = rollout.load_plan()
    if cohorts is None or cohort_id not in cohorts:
        return {
            "status": "restricted",
            "error_code": error_code or "cohort_not_authorized",
            "cohort_id": cohort_id,
            "monitoring_only": True,
            "formal_valuation": "disabled",
        }

    instant = now or datetime.now(timezone.utc)
    if instant.tzinfo is None:
        instant = instant.replace(tzinfo=timezone.utc)
    trade_date = instant.astimezone(CHINA_STANDARD_TIME).strftime("%Y%m%d")
    local_trade_date = trade_date
    cohort_codes = list(cohorts[cohort_id])
    recovery = _existing_retry_state(cohort_id, cohort_codes, trade_date)
    existing_batch_ids: list[str] = []
    if recovery is not None:
        if recovery.get("status") not in {"incomplete", "pass"}:
            return {
                "status": "blocked", "error_code": "cohort_current_chain_invalid",
                "cohort_id": cohort_id, "monitoring_only": True, "formal_valuation": "disabled",
            }
        recovery_date = recovery.get("trade_date")
        if recovery_date != local_trade_date:
            return {
                "status": "blocked", "error_code": "cohort_recovery_date_invalid",
                "cohort_id": cohort_id, "monitoring_only": True, "formal_valuation": "disabled",
            }
        existing_batch_ids = list(recovery.get("batch_ids") or [])

    # A cohort's predecessor must have survived a prior local trade date.
    # This makes the 20 -> 60 -> 150 -> 69 rollout observable and prevents
    # several newly-authorised cohorts from cascading in one after-close run.
    predecessor_date = ready.get("predecessor_audit_trade_date")
    if not isinstance(predecessor_date, str) or not re.fullmatch(r"[0-9]{8}", predecessor_date):
        return {
            "status": "restricted",
            "error_code": "predecessor_audit_date_invalid",
            "cohort_id": cohort_id,
            "monitoring_only": True,
            "formal_valuation": "disabled",
        }
    # Only MVP20 is deliberately split into the normal same-date first-five
    # batch plus its non-overlapping expansion batch.  Later cohorts still
    # require a completed predecessor from an earlier trade date and can never
    # cascade on the same close.
    allows_same_date_first5_partition = cohort_id == "cohort-01-mvp20"
    if not allows_same_date_first5_partition and predecessor_date >= local_trade_date:
        return {
            "status": "blocked",
            "error_code": "predecessor_audit_not_prior_trade_date",
            "cohort_id": cohort_id,
            "monitoring_only": True,
            "formal_valuation": "disabled",
        }
    if predecessor_date > trade_date or (predecessor_date == trade_date and not allows_same_date_first5_partition):
        return {
            "status": "blocked",
            "error_code": "predecessor_audit_not_prior_trade_date",
            "cohort_id": cohort_id,
            "monitoring_only": True,
            "formal_valuation": "disabled",
        }

    established_codes = [code for code in FIRST_FIVE if code in set(cohort_codes)]
    execution_codes = [code for code in cohort_codes if code not in set(established_codes)]
    history_codes = list(execution_codes)
    if recovery is not None:
        pending = recovery.get("pending_codes")
        if not isinstance(pending, list) or any(code not in execution_codes for code in pending):
            return {
                "status": "blocked", "error_code": "cohort_recovery_pending_set_invalid",
                "cohort_id": cohort_id, "monitoring_only": True, "formal_valuation": "disabled",
            }
        execution_codes = list(pending)
    scheduled_first5_batch_id: str | None = None
    if established_codes:
        # The normal after-close task always owns the five stable identities.
        # Before the overlapping MVP20 cohort may append its newly introduced
        # routes, demand a current-date receipt-bound audit for that scheduled
        # batch.  This prevents a stale predecessor audit from causing a
        # duplicate write or silently replacing first-five daily coverage.
        current_first5_passed, current_first5_trade_date = rollout.latest_first5_pass()
        if not current_first5_passed or current_first5_trade_date != trade_date:
            return {
                "status": "blocked",
                "error_code": "same_date_first5_audit_missing_or_not_passed",
                "cohort_id": cohort_id,
                "monitoring_only": True,
                "formal_valuation": "disabled",
            }
        from tools import audit_first5_monitoring_batch

        scheduled_first5_batch_id = audit_first5_monitoring_batch.latest_scheduled_batch_id(trade_date)
        if scheduled_first5_batch_id is None or len(execution_codes) != len(cohort_codes) - len(established_codes):
            return {
                "status": "blocked",
                "error_code": "same_date_first5_batch_unavailable",
                "cohort_id": cohort_id,
                "monitoring_only": True,
                "formal_valuation": "disabled",
            }

    try:
        from production_adapters import legacy_collection_guard
        legacy_collection_guard(tuple(cohort_codes), instant)
    except Exception:
        return {"status": "blocked", "error_code": "collection_lane_owns_scope_or_policy_unavailable",
                "cohort_id": cohort_id, "monitoring_only": True, "formal_valuation": "disabled"}

    # Candidate batches use the same bounded 0/5/15/30/60 recovery cycle as
    # the ordinary after-close batch. Only rows explicitly recorded as delayed
    # are retried; identity, receipt, unit and response-schema failures remain
    # fail-closed and cannot be converted into a successful cohort.
    if execution_codes:
        runner = DailyUpdateWorker()
        outcome = runner.run_retry_cycle(
            trade_date,
            codes=execution_codes,
            mode=f"monitoring-{cohort_id}-expansion" if established_codes else f"monitoring-{cohort_id}",
        )
    else:
        runner = DailyUpdateWorker()
        outcome = {"status": "success", "success_count": 0, "fail_count": 0,
                   "batch_id": existing_batch_ids[-1], "retry_batch_ids": []}
    if outcome.get('status') in {'success', 'partial', 'delayed'}:
        # The current retry cycle can take over an hour; use its actual end
        # time for the cooldown, not the timestamp captured before retries.
        history_now = now if now is not None else datetime.now(timezone.utc)
        historical_backfill = recover_one_lagged_history_day(runner, history_codes, history_now)
        if historical_backfill is not None:
            outcome['historical_backfill'] = historical_backfill
    outcome["cohort_id"] = cohort_id
    outcome["monitoring_only"] = True
    outcome["formal_valuation"] = "disabled"

    if cohort_id == "cohort-01-mvp20" and scheduled_first5_batch_id and outcome.get("retry_batch_ids"):
        from tools.finalize_retry_cohort import finalize_retry_cohort

        outcome = finalize_retry_cohort(outcome, scheduled_first5_batch_id, trade_date)
        return publish_desktop_runtime_metric_coverage(
            publish_desktop_research_evidence(publish_desktop_retained_history(outcome)))

    retry_ids = outcome.get("retry_batch_ids")
    if cohort_id != "cohort-01-mvp20":
        new_batch_ids = list(retry_ids) if isinstance(retry_ids, list) else []
        batch_ids = existing_batch_ids + new_batch_ids
        if not batch_ids and isinstance(outcome.get("batch_id"), str):
            batch_ids = [str(outcome["batch_id"])]
        audit = cohort_audit.audit_retry_chain_cohort(
            cohort_id, batch_ids, now=instant.astimezone(timezone.utc)
        )
        target = cohort_audit.AUDIT_DIRECTORY / (
            f"cohort-monitoring-audit-{cohort_id}-{audit['trade_date']}-retry-"
            f"{batch_ids[-1] if batch_ids else 'none'}.json"
        )
        # Metadata alone may record a failure, never grant later-cohort
        # admission. A complete chain still needs the independent desktop
        # value readback and signed v6 receipt below.
        if audit["status"] != "pass":
            cohort_audit.atomic_write_composite(target, audit)
        outcome["cohort_recovery"] = bool(existing_batch_ids)
        outcome["cohort_batch_ids"] = batch_ids
        outcome["cohort_recovered_route_count"] = len(cohort_codes) - len(execution_codes)
        outcome["target_trade_date"] = str(audit["trade_date"])
        outcome["cohort_audit_status"] = str(audit["status"])
        outcome["cohort_audit_error_code"] = str(audit["error_code"])
        if audit["status"] != "pass":
            outcome["status"] = "blocked"
            outcome["error_code"] = "cohort_retry_chain_incomplete"
        else:
            from tools.cohort_projection import finalize
            outcome = finalize(outcome, audit, instant)
        return publish_desktop_runtime_metric_coverage(
            publish_desktop_research_evidence(
                publish_desktop_retained_history(
                    publish_desktop_monitoring_market(publish_desktop_monitoring_status(outcome))
                )
            )
        )

    batch_id = outcome.get("batch_id")
    if (
        outcome.get("status") != "success"
        or outcome.get("success_count") != len(execution_codes)
        or outcome.get("fail_count") != 0
        or not isinstance(batch_id, str)
        or not BATCH_ID.fullmatch(batch_id)
    ):
        outcome["cohort_audit_status"] = "not_attempted"
        # A retry may report success for only its delayed subset. That is not
        # a clean cohort outcome and must not produce a successful task exit.
        if outcome.get("status") == "success":
            outcome["status"] = "blocked"
            outcome["error_code"] = "cohort_batch_incomplete_for_audit"
        return publish_desktop_runtime_metric_coverage(
            publish_desktop_research_evidence(
                publish_desktop_retained_history(
                    publish_desktop_monitoring_market(publish_desktop_monitoring_status(outcome))
                )
            )
        )

    if established_codes and scheduled_first5_batch_id is not None:
        audit = cohort_audit.audit_first_cohort_expansion(
            cohort_id,
            scheduled_first5_batch_id,
            batch_id,
            now=instant.astimezone(timezone.utc),
        )
        target = cohort_audit.AUDIT_DIRECTORY / f"cohort-monitoring-audit-{cohort_id}-{audit['trade_date']}-composite-{scheduled_first5_batch_id}-{batch_id}.json"
        cohort_audit.atomic_write_composite(target, audit)
        outcome["cohort_established_route_count"] = len(established_codes)
        outcome["cohort_expansion_route_count"] = len(execution_codes)
    else:
        audit = cohort_audit.audit(cohort_id, batch_id, now=instant.astimezone(timezone.utc))
        target = cohort_audit.AUDIT_DIRECTORY / f"cohort-monitoring-audit-{cohort_id}-{audit['trade_date']}-{batch_id}.json"
        cohort_audit._atomic_write(target, audit)
    outcome["cohort_audit_status"] = str(audit["status"])
    outcome["cohort_audit_error_code"] = str(audit["error_code"])
    # A worker-success result is not enough to promote or even report a cohort
    # task as clean: its same-batch, receipt-bound audit is a separate gate.
    # Preserve the written monitoring rows and the precise audit evidence, but
    # make the scheduler outcome visibly blocked when that audit does not pass.
    if audit["status"] != "pass":
        outcome["status"] = "blocked"
        outcome["error_code"] = "cohort_audit_failed"
    return publish_desktop_runtime_metric_coverage(
        publish_desktop_research_evidence(
            publish_desktop_retained_history(
                publish_desktop_monitoring_market(publish_desktop_monitoring_status(outcome))
            )
        )
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run one authorised Guanlan candidate monitoring cohort.")
    parser.add_argument("--cohort", choices=[name for name, _ in rollout.EXPECTED_COHORTS], required=True)
    parser.add_argument("--execute", action="store_true")
    parser.add_argument("--acknowledge-monitoring-only", action="store_true")
    args = parser.parse_args(argv)
    if not args.execute or not args.acknowledge_monitoring_only:
        parser.error("--execute and --acknowledge-monitoring-only are both required")
    result = execute(cohort_id=args.cohort)
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    # A Task Scheduler success means the cohort has both completed its worker
    # batch and passed its independent receipt/identity audit. Every other
    # state must remain visible to the operator as a failed or deferred run.
    return 0 if result.get("status") == "success" else 1


if __name__ == "__main__":
    raise SystemExit(main())
