"""Audit-gated entrypoint for future after-close local monitoring.

Without ``--execute`` it reports the currently authorised route set. With both
explicit switches it invokes the worker for that exact already-audited set. It
never selects a later cohort on its own and never enables formal valuation,
metrics, exports, or commercial services.
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from datetime import datetime, time, timedelta, timezone
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from basic_metrics_monitor import BasicMetricsMonitor, admitted_metric_codes
import guanlan_update_worker as worker_module
from guanlan_update_worker import AUTOMATIC_BACKFILL_MODE, DailyUpdateWorker
from tools.resolve_authorized_monitoring_schedule import resolve


# The embedded CPython runtime deliberately has no third-party ``tzdata``
# package. China Standard Time has no daylight-saving transition, so the
# fixed UTC+08:00 offset is the portable and auditable local schedule clock.
CHINA_STANDARD_TIME = timezone(timedelta(hours=8), name="China Standard Time")
AFTER_CLOSE_START = time(16, 0)
METRIC_RETRY_DELAYS_MINUTES = (5, 15, 30, 60)
RETRYABLE_METRIC_ERRORS = frozenset({
    "metrics_source_exception",
    "metrics_source_rejected",
    "metrics_response_too_large",
    "metrics_response_schema_invalid",
    "metrics_target_row_missing",
})
AUTOMATIC_BACKFILL_LOOKBACK_DAYS = worker_module.AUTOMATIC_BACKFILL_MAX_AGE_DAYS


def plan_automatic_backfill(
    runner: object,
    active_codes: list[str],
    now: datetime,
) -> dict[str, object]:
    """Return one bounded, evidence-backed historical monitoring gap.

    A planned gap must have been attempted by the ordinary scheduled monitor,
    must be older than today's target, and may contain only currently audited
    identities that still lack an append-only ``index_daily`` row. This planner
    performs local SQLite reads only; it cannot create a provider, credential,
    batch, metric, or valuation record.
    """
    if not active_codes or not all(isinstance(code, str) and code for code in active_codes):
        return {"status": "restricted", "error_code": "automatic_backfill_scope_invalid"}
    if any(worker_module._normalized_code_variant(code) in worker_module.HARD_REJECT_930903_NORMALIZED_VARIANTS for code in active_codes):
        return {"status": "restricted", "error_code": "hard_rejected_930903_variant"}
    local_today = now.astimezone(CHINA_STANDARD_TIME).date()
    earliest = (local_today - timedelta(days=AUTOMATIC_BACKFILL_LOOKBACK_DAYS)).strftime("%Y%m%d")
    today = local_today.strftime("%Y%m%d")
    database = getattr(runner, "db_path", worker_module.RUNTIME_DB)
    connection: sqlite3.Connection | None = None
    try:
        connection = worker_module.runtime_connection(database)
        connection.execute('PRAGMA query_only=ON')
        # A historical row is a recoverable gap only when its scheduled batch
        # already attempted exactly the currently audited route scope.  A
        # smaller, formerly-authorised scope must not be reinterpreted as a
        # missing member of a later cohort: it can already have an append-only
        # row, and retrying it would both collide with that row and blur the
        # historical authorisation boundary.
        candidates = connection.execute(
            """SELECT batch_id, target_trade_date
               FROM daily_update_batches
               WHERE mode='scheduled' AND status IN ('success','delayed','partial')
                 AND success_count>=0 AND fail_count>=0 AND success_count+fail_count=?
                 AND target_trade_date >= ? AND target_trade_date < ?
               ORDER BY target_trade_date ASC""",
            (len(active_codes), earliest, today),
        ).fetchall()
        placeholders = ",".join("?" for _ in active_codes)
        plans = []
        for candidate in candidates:
            batch_id = str(candidate[0])
            target = str(candidate[1])
            # Count equality is only a prefilter.  A batch may be retried
            # solely when its recorded identity set is exactly the active,
            # already-audited set.  This prevents a same-sized but different
            # historical cohort from being silently recast as today's scope.
            scope_rows = connection.execute(
                """SELECT code
                   FROM daily_update_items
                   WHERE batch_id=? AND target_trade_date=?""",
                (batch_id, target),
            ).fetchall()
            candidate_codes = [str(row[0]) for row in scope_rows]
            if (
                len(candidate_codes) != len(active_codes)
                or len(set(candidate_codes)) != len(candidate_codes)
                or set(candidate_codes) != set(active_codes)
            ):
                continue
            rows = connection.execute(
                f"""SELECT d.code
                    FROM index_daily d
                    JOIN source_receipt r ON r.response_digest=d.receipt_digest
                    JOIN daily_update_items i ON i.batch_id=d.batch_id AND i.code=d.code
                         AND i.target_trade_date=d.trade_date
                    JOIN daily_update_batches b ON b.batch_id=d.batch_id
                    WHERE d.trade_date=? AND d.code IN ({placeholders})
                      AND d.quality_status='accepted' AND d.canonical_code=d.code
                      AND d.variant='PR' AND d.receipt_digest<>''
                      AND r.status='accepted' AND r.code=d.code
                      AND r.canonical_code=d.canonical_code
                      AND r.provider_code=d.provider_code AND r.variant=d.variant
                      AND r.actual_data_date=d.trade_date
                      AND r.target_trade_date=d.trade_date AND r.batch_id=d.batch_id
                      AND i.status='updated' AND i.receipt_digest=d.receipt_digest
                      AND b.status IN ('success','partial','delayed')""",
                (target, *active_codes),
            ).fetchall()
            accepted = {str(row[0]) for row in rows}
            # A later, genuine retry/backfill batch can already own this day.
            # Never request its append-only row again merely because it does
            # not belong to the original partially failed scheduled batch.
            present = {str(row[0]) for row in connection.execute(
                f'SELECT code FROM index_daily WHERE trade_date=? AND code IN ({placeholders})',
                (target, *active_codes))}
            if present - accepted:
                return {'status': 'restricted', 'error_code': 'automatic_backfill_existing_evidence_unverified'}
            missing = [code for code in active_codes if code not in accepted]
            if missing:
                counts = {}
                for code in missing:
                    counts[code] = connection.execute(
                        'SELECT count(*) FROM daily_update_items i JOIN daily_update_batches b ON b.batch_id=i.batch_id WHERE b.mode=? AND i.code=? AND i.target_trade_date=?',
                        (AUTOMATIC_BACKFILL_MODE, code, target)).fetchone()[0]
                least_attempts = min(counts.values())
                plans.append((least_attempts, target, {
                    "status": "planned",
                    "target_trade_date": target,
                    "codes": [code for code in missing if counts[code] == least_attempts],
                    "lookback_days": AUTOMATIC_BACKFILL_LOOKBACK_DAYS,
                }))
        if plans:
            return min(plans, key=lambda item: (item[0], item[1]))[2]
        return {"status": "not_needed", "lookback_days": AUTOMATIC_BACKFILL_LOOKBACK_DAYS}
    except sqlite3.Error:
        return {"status": "unavailable", "error_code": "automatic_backfill_local_audit_unavailable"}
    finally:
        if connection is not None:
            connection.close()


def recover_one_automatic_backfill(
    outcome: dict[str, object],
    runner: object,
    active_codes: list[str],
    now: datetime,
) -> dict[str, object]:
    """Attempt exactly one oldest local gap after a complete current batch.

    The current-day result remains visible as such. A failed historical recovery
    is separately marked pending so Task Scheduler can report an incomplete
    recovery without relabelling today's accepted data as old.
    """
    result = dict(outcome)
    if result.get("status") != "success" or result.get("success_count") != len(active_codes) or result.get("fail_count") != 0:
        result["automatic_backfill"] = {"status": "not_eligible", "error_code": "current_monitoring_batch_incomplete"}
        return result
    planned = plan_automatic_backfill(runner, active_codes, now)
    if planned.get("status") != "planned":
        result["automatic_backfill"] = planned
        return result
    target = planned.get("target_trade_date")
    codes = planned.get("codes")
    if not isinstance(target, str) or not isinstance(codes, list) or not all(isinstance(code, str) for code in codes):
        result["automatic_backfill"] = {"status": "restricted", "error_code": "automatic_backfill_plan_invalid"}
        return result
    try:
        recovered = runner.run_once(target, codes, mode=AUTOMATIC_BACKFILL_MODE)
    except Exception:
        recovered = {"status": "blocked", "error_code": "automatic_backfill_runner_exception"}
    result["automatic_backfill"] = dict(recovered) if isinstance(recovered, dict) else {"status": "blocked", "error_code": "automatic_backfill_runner_invalid"}
    if result["automatic_backfill"].get("status") != "success":
        result["automatic_backfill_pending"] = True
    return result


def _retryable_metric_result(value: object) -> bool:
    """Only retriable source availability failures may delay the scheduled task."""
    return isinstance(value, dict) and value.get("status") != "success" and isinstance(value.get("error_code"), str) and value["error_code"] in RETRYABLE_METRIC_ERRORS


def after_close_window(now: datetime | None = None) -> tuple[bool, str]:
    """Allow a scheduled run only after the local A-share close window.

    This is intentionally a coarse outer gate. The worker remains responsible
    for the signed local trading-calendar and source-license preflights, which
    also reject market holidays. Keeping this check before ``resolve`` means a
    weekend or early invocation cannot reach credentials, the worker, SQLite,
    or a provider adapter.
    """
    instant = now or datetime.now(timezone.utc)
    if instant.tzinfo is None:
        instant = instant.replace(tzinfo=timezone.utc)
    local_now = instant.astimezone(CHINA_STANDARD_TIME)
    if local_now.weekday() >= 5:
        return False, "non_business_day_local"
    if local_now.time() < AFTER_CLOSE_START:
        return False, "before_after_close_window"
    return True, ""


def existing_complete_current_batch(
    runner: object,
    active_codes: list[str],
    now: datetime,
) -> str | None:
    """Return a receipt-bound same-day batch for an idempotent hourly rerun.

    The hourly health trigger must not overwrite append-only market rows.  It
    may reuse a batch only when that one successful scheduled batch contains
    exactly the currently audited scope and every item, market row and source
    receipt still binds to the same code, date, digest and batch.
    """
    database = getattr(runner, "db_path", None)
    if database is None or not active_codes or len(set(active_codes)) != len(active_codes):
        return None
    target = now.astimezone(CHINA_STANDARD_TIME).strftime("%Y%m%d")
    connection: sqlite3.Connection | None = None
    try:
        connection = worker_module.runtime_connection(database)
        candidates = connection.execute(
            """SELECT batch_id FROM daily_update_batches
               WHERE target_trade_date=? AND mode='scheduled' AND status='success'
                 AND success_count=? AND fail_count=0
               ORDER BY ended_at DESC""",
            (target, len(active_codes)),
        ).fetchall()
        expected = set(active_codes)
        for candidate in candidates:
            batch_id = str(candidate[0])
            items = connection.execute(
                """SELECT code, receipt_digest FROM daily_update_items
                   WHERE batch_id=? AND target_trade_date=? AND status='updated'""",
                (batch_id, target),
            ).fetchall()
            if len(items) != len(active_codes) or {str(row[0]) for row in items} != expected:
                continue
            item_digests = {str(row[0]): str(row[1]) for row in items}
            if any(not digest for digest in item_digests.values()):
                continue
            rows = connection.execute(
                """SELECT d.code, d.receipt_digest, r.response_digest
                   FROM index_daily d
                   JOIN source_receipt r
                     ON r.response_digest=d.receipt_digest AND r.batch_id=d.batch_id
                   WHERE d.batch_id=? AND d.trade_date=?
                     AND d.quality_status='accepted' AND d.canonical_code=d.code
                     AND d.variant='PR' AND r.status='accepted'
                     AND r.canonical_code=d.code AND r.provider_code=d.provider_code
                     AND r.variant=d.variant AND r.target_trade_date=d.trade_date
                     AND r.actual_data_date=d.trade_date""",
                (batch_id, target),
            ).fetchall()
            if len(rows) != len(active_codes) or {str(row[0]) for row in rows} != expected:
                continue
            if all(item_digests[str(row[0])] == str(row[1]) == str(row[2]) for row in rows):
                return batch_id
    except (sqlite3.Error, OSError, ValueError):
        return None
    finally:
        if connection is not None:
            connection.close()
    return None


def current_scope_coverage(
    runner: object,
    active_codes: list[str],
    now: datetime,
) -> dict[str, object] | None:
    """Read receipt-bound same-day coverage across immutable batches.

    Accepted rows from an earlier partial batch remain valid because
    ``index_daily`` is append-only. Hourly recovery must request only the
    identities that are still missing.
    """
    database = getattr(runner, "db_path", None)
    if database is None or not active_codes or len(set(active_codes)) != len(active_codes):
        return None
    target = now.astimezone(CHINA_STANDARD_TIME).strftime("%Y%m%d")
    connection: sqlite3.Connection | None = None
    try:
        connection = worker_module.runtime_connection(database)
        rows = connection.execute(
            """SELECT d.code, d.batch_id, d.receipt_digest, i.receipt_digest,
                      r.response_digest
               FROM index_daily d
               JOIN daily_update_batches b
                 ON b.batch_id=d.batch_id AND b.target_trade_date=d.trade_date
                AND b.mode='scheduled'
               JOIN daily_update_items i
                 ON i.batch_id=d.batch_id AND i.code=d.code
                AND i.target_trade_date=d.trade_date AND i.status='updated'
               JOIN source_receipt r
                 ON r.response_digest=d.receipt_digest AND r.batch_id=d.batch_id
               WHERE d.trade_date=? AND d.quality_status='accepted'
                 AND d.canonical_code=d.code AND d.variant='PR'
                 AND r.status='accepted' AND r.canonical_code=d.code
                 AND r.provider_code=d.provider_code AND r.variant=d.variant
                 AND r.target_trade_date=d.trade_date
                 AND r.actual_data_date=d.trade_date""",
            (target,),
        ).fetchall()
        expected = set(active_codes)
        accepted: dict[str, str] = {}
        # Preserve zero-success retries too. Accepted prices alone cannot
        # reconstruct a complete, ordered execution chain.
        batch_ids = [str(row[0]) for row in connection.execute(
            "SELECT batch_id FROM daily_update_batches WHERE target_trade_date=? "
            "AND mode='scheduled' ORDER BY started_at,batch_id", (target,)).fetchall()]
        for row in rows:
            code, batch_id = str(row[0]), str(row[1])
            digests = (str(row[2]), str(row[3]), str(row[4]))
            if code not in expected or not digests[0] or len(set(digests)) != 1:
                continue
            if code in accepted and accepted[code] != batch_id:
                return None
            accepted[code] = batch_id
        return {
            "target_trade_date": target,
            "accepted_codes": [code for code in active_codes if code in accepted],
            "missing_codes": [code for code in active_codes if code not in accepted],
            "batch_ids": batch_ids,
        }
    except (sqlite3.Error, OSError, ValueError):
        return None
    finally:
        if connection is not None:
            connection.close()


def verify_current_scheduled_chain(runner, active_codes, now):
    """Never restart a malformed chain or splice a newly admitted scope into it."""
    from tools.cohort_projection import scheduled_codes, verify_run_ledger
    from tools.monitoring_retry_chain import inspect_chain
    database = getattr(runner, 'db_path', None)
    if database is None:
        return None
    connection = None
    try:
        connection = sqlite3.connect(Path(database).resolve().as_uri() + '?mode=ro', uri=True)
        connection.execute('PRAGMA query_only=ON')
        connection.execute('BEGIN')
        target = now.astimezone(CHINA_STANDARD_TIME).strftime('%Y%m%d')
        batches = [row[0] for row in connection.execute(
            "SELECT batch_id FROM daily_update_batches WHERE target_trade_date=? "
            "AND mode='scheduled' ORDER BY started_at,batch_id", (target,))]
        if not batches:
            return None
        original_codes = scheduled_codes(connection, batches)
        if list(original_codes) != list(active_codes):
            return {'status': 'blocked', 'error_code': 'scheduled_scope_change_deferred_to_next_trade_day'}
        verify_run_ledger(connection, batches)
        result = inspect_chain(connection, batches, active_codes, 'scheduled', require_complete=False)
        if result.get('status') not in ('pass', 'incomplete'):
            return {'status': 'blocked', 'error_code': result.get('error_code') or 'scheduled_chain_invalid'}
        return result
    except (sqlite3.Error, OSError, ValueError):
        return {'status': 'blocked', 'error_code': 'scheduled_chain_unreadable'}
    finally:
        if connection is not None:
            connection.close()


def verified_chain_coverage(chain, active_codes):
    """Consume the validated pending set; never fall back to a full fetch."""
    pending = chain.get('pending_codes')
    batches = chain.get('batch_ids')
    if (chain.get('status') not in ('pass', 'incomplete') or not isinstance(pending, list)
            or not isinstance(batches, list) or not batches
            or len(set(pending)) != len(pending) or not set(pending).issubset(active_codes)
            or (chain['status'] == 'pass') != (not pending)):
        raise ValueError('scheduled_chain_coverage_invalid')
    return dict(target_trade_date=chain['trade_date'], batch_ids=batches,
                accepted_codes=[code for code in active_codes if code not in pending],
                missing_codes=[code for code in active_codes if code in pending])


def collect_admitted_basic_metrics(
    outcome: dict[str, object],
    price_codes: list[str],
    now: datetime | None = None,
    runner: object | None = None,
    sleeper: object | None = None,
    admitted_codes_resolver: object | None = None,
) -> dict[str, object]:
    """Collect admitted fields after price success with bounded source-only retries.

    The retry sequence is 5/15/30/60 minutes.  Credential, licence, identity,
    receipt and schema gates fail closed immediately; retries never rerun prices,
    alter their accepted evidence, or enable formal valuation.
    """
    result = dict(outcome)
    result["basic_metrics_monitoring"] = "not_attempted"
    result["basic_metrics_attempt_count"] = 0
    result["basic_metrics_retry_delays_minutes"] = []
    if result.get("status") != "success":
        result["basic_metrics_error_code"] = "price_batch_not_success"
        return result
    resolver = admitted_codes_resolver if admitted_codes_resolver is not None else admitted_metric_codes
    if not callable(resolver):
        result["basic_metrics_monitoring"] = "restricted"
        result["basic_metrics_error_code"] = "metrics_admission_resolver_invalid"
        return result
    try:
        configured_codes, admission_error = resolver()
    except Exception:
        result["basic_metrics_monitoring"] = "restricted"
        result["basic_metrics_error_code"] = "metrics_admission_unavailable"
        return result
    if (
        not isinstance(configured_codes, tuple)
        or not all(isinstance(code, str) and code for code in configured_codes)
        or not isinstance(admission_error, str)
    ):
        result["basic_metrics_monitoring"] = "restricted"
        result["basic_metrics_error_code"] = "metrics_admission_invalid"
        return result
    if admission_error:
        result["basic_metrics_monitoring"] = "restricted"
        result["basic_metrics_error_code"] = admission_error
        return result
    configured = set(configured_codes)
    admitted = [code for code in price_codes if code in configured]
    if not admitted:
        result["basic_metrics_error_code"] = "no_metric_route_admitted"
        return result
    instant = now or datetime.now(timezone.utc)
    if instant.tzinfo is None:
        instant = instant.replace(tzinfo=timezone.utc)
    target = instant.astimezone(CHINA_STANDARD_TIME).strftime("%Y%m%d")
    candidate = runner if runner is not None else BasicMetricsMonitor()
    if not hasattr(candidate, "run_once"):
        result["basic_metrics_monitoring"] = "restricted"
        result["basic_metrics_error_code"] = "metrics_runner_invalid"
        return result
    delay = sleeper if sleeper is not None else __import__("time").sleep
    if not callable(delay):
        result["basic_metrics_monitoring"] = "restricted"
        result["basic_metrics_error_code"] = "metrics_retry_sleeper_invalid"
        return result
    metric_result: object = None
    pending = list(admitted)
    completed: dict[str, dict[str, object]] = {}
    terminal: dict[str, dict[str, object]] = {}
    def stop_retry(error_code: str) -> dict[str, object]:
        # Earlier validated commits survive a later exception or malformed
        # response. Nothing from the failed response is accepted as completed.
        result["basic_metrics_monitoring"] = "partial" if completed else "restricted"
        result["basic_metrics_error_code"] = error_code
        result["basic_metrics_completed_codes"] = sorted(completed)
        result["basic_metrics_pending_codes"] = sorted(pending)
        result["basic_metrics_terminal_codes"] = sorted(terminal)
        result["basic_metrics_route_count"] = len(admitted)
        return result

    for attempt in range(len(METRIC_RETRY_DELAYS_MINUTES) + 1):
        try:
            metric_result = candidate.run_once(target, pending, mode="scheduled")
        except Exception:
            result["basic_metrics_attempt_count"] = attempt + 1
            return stop_retry("metrics_runner_exception")
        result["basic_metrics_attempt_count"] = attempt + 1
        if not isinstance(metric_result, dict):
            return stop_retry("metrics_runner_invalid_result")
        # Keep successful per-index commits out of subsequent source retries.
        # Raw rows are append-only: retrying a completed identity would produce
        # a duplicate-date failure and could mask successful recovery elsewhere.
        items = metric_result.get("items")
        if isinstance(items, list):
            # The aggregate's first error cannot decide retry eligibility for
            # another identity. Validate the response scope before partitioning.
            item_codes = [item.get("code") for item in items if isinstance(item, dict)]
            if len(item_codes) != len(items) or not all(isinstance(code, str) for code in item_codes) or len(set(item_codes)) != len(item_codes) or set(item_codes) != set(pending):
                return stop_retry("metrics_runner_invalid_result")
            for item in items:
                if item.get("status") == "success":
                    completed[str(item["code"])] = item
                elif not _retryable_metric_result({**item, "error_code": item.get("error_code", metric_result.get("error_code"))}):
                    terminal[str(item["code"])] = {**item, "error_code": item.get("error_code", metric_result.get("error_code"))}
            pending = [code for code in pending if code not in completed and code not in terminal]
            retry_needed = bool(pending)
        else:
            if metric_result.get("status") == "success":
                completed.update({code: metric_result for code in pending})
                pending = []
            retry_needed = _retryable_metric_result(metric_result)
        if not retry_needed or attempt == len(METRIC_RETRY_DELAYS_MINUTES):
            break
        minutes = METRIC_RETRY_DELAYS_MINUTES[attempt]
        result["basic_metrics_retry_delays_minutes"].append(minutes)
        try:
            delay(minutes * 60)
        except Exception:
            return stop_retry("metrics_retry_wait_failed")
    # Per-index completion owns the verdict. An aggregate success cannot hide
    # an exhausted source retry, and an old aggregate partial cannot hide a
    # complete set of successful per-index commits.
    complete = set(completed) == set(admitted) and not pending and not terminal
    result["basic_metrics_monitoring"] = "success" if complete else ("partial" if completed else "restricted")
    if terminal:
        result["basic_metrics_terminal_codes"] = sorted(terminal)
    result["basic_metrics_pending_codes"] = sorted(pending)
    result["basic_metrics_route_count"] = len(admitted)
    result["basic_metrics_completed_codes"] = sorted(completed)
    error_code = next(iter(terminal.values())).get("error_code") if terminal else metric_result.get("error_code")
    if isinstance(error_code, str) and error_code:
        result["basic_metrics_error_code"] = error_code
    return result


def refresh_completed_metric_sources(outcome, execution_codes, database, trade_date, *, refresher=None):
    """Bridge successful identities independently, preserving aggregate failure.

    Never let a failed peer suppress a completed index's chart source refresh.
    Each call still uses the source adapter's calendar, receipt and route gates;
    no price retries, cohort expansion or formal valuation occur here.
    """
    if outcome.get("status") != "success" or outcome.get("basic_metrics_monitoring") not in {"success", "partial"}:
        return outcome
    from daily_valuation.source_refresh import DAILY_SOURCE_ROUTES, refresh_day
    result = dict(outcome)
    completed = outcome.get("basic_metrics_completed_codes")
    if (not isinstance(completed, list) or not all(isinstance(c, str) for c in completed)
            or len(set(completed)) != len(completed) or not set(completed).issubset(execution_codes)):
        result["daily_source_refresh"] = {"status": "failed", "error_code": "completed_metric_scope_invalid"}
        return result
    codes = [c for c in completed if c in DAILY_SOURCE_ROUTES]
    if not codes:
        return result
    run = refresher if refresher is not None else refresh_day
    entries = []
    for code in codes:
        try:
            current = run(database, [code], trade_date, authorized=True)
            items = current.get("indices") if isinstance(current, dict) else None
            valid = (isinstance(current, dict) and current.get("trade_date") == trade_date
                and isinstance(items, list) and len(items) == 1 and isinstance(items[0], dict)
                and items[0].get("code") == code)
            if valid and current.get("status") in {"complete", "partial"} and items[0].get("status") in {"updated", "already_present"}:
                entry = {"code": code, "status": items[0]["status"]}
                recovery = items[0].get("recovery")
                if recovery is not None:
                    recovered = (isinstance(recovery, dict)
                        and recovery.get("status") in {"not_needed", "updated", "already_present"}
                        and recovery.get("remaining_days", 0) == 0)
                    entry["recovery_status"] = "complete" if recovered else "pending"
                if current.get("status") == "partial":
                    entry["recovery_status"] = "pending"
                entries.append(entry)
            elif valid and current.get("status") == "pending_source" and items[0].get("status") == "pending_source":
                entries.append({"code": code, "status": "pending_source"})
            else:
                entries.append({"code": code, "status": "failed", "error_code": "daily_source_result_invalid"})
        except Exception:
            # A bounded failure must not cancel the next independent identity.
            # Do not include provider exception text or account information.
            entries.append({"code": code, "status": "failed", "error_code": "daily_source_refresh_failed"})
    result["daily_source_refresh"] = {
        "status": "complete" if all(e["status"] in {"updated", "already_present"} and e.get("recovery_status") != "pending" for e in entries) else "partial",
        "trade_date": trade_date, "indices": entries, "basis": "source_snapshot_not_pit"}
    return result


def mark_basic_metrics_restricted(outcome: dict[str, object]) -> dict[str, object]:
    """Keep automatic price monitoring inside its currently approved boundary.

    Retained metric coverage is visible to the desktop as historical coverage,
    but no scheduled price batch may turn that into a new `index_metrics_daily`
    write before each field route, unit, variant, licence and independent field
    receipt gate has its own activation evidence.  The status is explicit so a
    missing field is never mistaken for a current valuation input.
    """
    result = dict(outcome)
    result["basic_metrics_monitoring"] = "restricted"
    result["basic_metrics_attempt_count"] = 0
    result["basic_metrics_retry_delays_minutes"] = []
    result["basic_metrics_error_code"] = "metrics_monitoring_not_authorized"
    return result


def publish_desktop_monitoring_status(
    outcome: dict[str, object],
    writer: object | None = None,
) -> dict[str, object]:
    """Publish only the DPAPI-authenticated, value-free desktop status.

    The after-close entry point calls the worker as a library, so it must not
    rely on the worker command-line wrapper to publish this local envelope.
    Publication is best-effort: it cannot alter the accepted monitoring result,
    start a source call, or expose a database/credential to the desktop shell.
    """
    try:
        if writer is None:
            from desktop_monitoring_snapshot import write_local_monitoring_status_snapshot

            writer = write_local_monitoring_status_snapshot
        if not callable(writer):
            raise ValueError("desktop_status_writer_invalid")
        writer()
        outcome["desktop_status_snapshot"] = "written"
    except (OSError, ValueError, sqlite3.Error):
        outcome["desktop_status_snapshot"] = "unavailable"
    return outcome


def publish_desktop_monitoring_market(
    outcome: dict[str, object],
    writer: object | None = None,
) -> dict[str, object]:
    """Publish the separately authenticated, receipt-bound market projection.

    This path is deliberately independent from the value-free status envelope.
    A snapshot can contain zero rows while licences or receipts are pending;
    failure to publish it cannot make a monitoring batch succeed or fail.
    """
    try:
        if writer is None:
            from desktop_monitoring_market_snapshot import write_local_monitoring_market_snapshot

            writer = write_local_monitoring_market_snapshot
        if not callable(writer):
            raise ValueError("desktop_market_writer_invalid")
        if outcome.get("cohort_id") == "cohort-01-mvp20" and outcome.get("retry_batch_ids"):
            writer(retry_cohort_id=outcome["cohort_id"], retry_batch_ids=outcome["retry_batch_ids"])
        else:
            writer()
        outcome["desktop_market_snapshot"] = "written"
    except (OSError, ValueError, sqlite3.Error):
        outcome["desktop_market_snapshot"] = "unavailable"
    return outcome


def publish_desktop_research_evidence(
    outcome: dict[str, object],
    writer: object | None = None,
) -> dict[str, object]:
    """Publish local product/constituent coverage only when verified evidence exists.

    This publisher reads the local runtime database in read-only mode and writes
    a count-only DPAPI/HMAC envelope. It cannot call a provider, use a token,
    change the monitoring result or turn on any formal valuation feature.
    """
    try:
        if writer is None:
            from desktop_research_evidence_snapshot import write_local_research_evidence_snapshot

            writer = write_local_research_evidence_snapshot
        if not callable(writer):
            raise ValueError("desktop_research_evidence_writer_invalid")
        writer()
        outcome["desktop_research_evidence_snapshot"] = "written"
    except (OSError, ValueError, sqlite3.Error):
        outcome["desktop_research_evidence_snapshot"] = "unavailable"
    return outcome


def publish_desktop_runtime_metric_coverage(
    outcome: dict[str, object],
    writer: object | None = None,
) -> dict[str, object]:
    """Refresh the value-free runtime metric coverage projection.

    This reads the local runtime SQLite file in read-only mode and writes only
    identity-bound field names, dates and counts. It cannot download metrics,
    alter a monitoring outcome or enable any formal valuation feature.
    """
    try:
        if writer is None:
            from desktop_runtime_metric_coverage_snapshot import write_runtime_metric_coverage_snapshot

            writer = write_runtime_metric_coverage_snapshot
        if not callable(writer):
            raise ValueError("desktop_runtime_metric_coverage_writer_invalid")
        writer()
        outcome["desktop_runtime_metric_coverage"] = "written"
    except (OSError, ValueError, sqlite3.Error):
        outcome["desktop_runtime_metric_coverage"] = "unavailable"
    return outcome


def publish_desktop_runtime_metric_observations(
    outcome: dict[str, object],
    writer: object | None = None,
) -> dict[str, object]:
    """Publish receipt-bound monitoring values without changing any outcome.

    The exporter opens SQLite read-only and writes a DPAPI/HMAC envelope. It
    cannot call a source, retrieve a credential, expose a provider response, or
    enable formal valuation. A missing projection is a separate desktop-state
    failure and never changes the price or metrics batch result.
    """
    try:
        if writer is None:
            from desktop_runtime_metric_observation_snapshot import write_runtime_metric_observation_snapshot

            writer = write_runtime_metric_observation_snapshot
        if not callable(writer):
            raise ValueError("desktop_runtime_metric_observation_writer_invalid")
        writer()
        outcome["desktop_runtime_metric_observation_snapshot"] = "written"
    except (OSError, ValueError, sqlite3.Error):
        outcome["desktop_runtime_metric_observation_snapshot"] = "unavailable"
    return outcome

def publish_desktop_retained_metric_observations(
    outcome: dict[str, object],
    writer: object | None = None,
) -> dict[str, object]:
    """Refresh only the bounded historical PE/PB projection for the desktop.

    This exporter opens SQLite read-only and keeps every observation labelled
    retained-definition-pending. It cannot call a provider or unlock formal
    valuation, scores, percentiles, bands, exports, or recommendations.
    """
    try:
        if writer is None:
            from desktop_retained_metric_observation_snapshot import write_retained_metric_observation_snapshot

            writer = write_retained_metric_observation_snapshot
        if not callable(writer):
            raise ValueError("desktop_retained_metric_observation_writer_invalid")
        writer()
        outcome["desktop_retained_metric_observation_snapshot"] = "written"
    except (OSError, ValueError, sqlite3.Error):
        outcome["desktop_retained_metric_observation_snapshot"] = "unavailable"
    return outcome

def publish_desktop_retained_history(
    outcome: dict[str, object],
    coverage_exporter: object | None = None,
    catalog_history_exporter: object | None = None,
    metric_coverage_exporter: object | None = None,
) -> dict[str, object]:
    """Refresh bounded, hash-anchored retained history and metric projections.

    Both exporters open the runtime database in SQLite read-only mode and write
    bounded desktop caches atomically.  They do not call a provider, read a
    credential, add metrics, or change the monitoring batch outcome.  Keeping
    the two results separate makes a missing history series visible to the
    desktop without allowing a partial export to masquerade as fresh data.
    """
    try:
        if coverage_exporter is None:
            from tools.export_desktop_history_coverage import export as coverage_exporter
        if not callable(coverage_exporter):
            raise ValueError("desktop_history_coverage_exporter_invalid")
        coverage_exporter()
        outcome["desktop_history_coverage_snapshot"] = "written"
    except (ImportError, OSError, ValueError, sqlite3.Error):
        outcome["desktop_history_coverage_snapshot"] = "unavailable"

    try:
        if catalog_history_exporter is None:
            from tools.export_desktop_catalog_history import export as catalog_history_exporter
        if not callable(catalog_history_exporter):
            raise ValueError("desktop_catalog_history_exporter_invalid")
        catalog_history_exporter()
        outcome["desktop_catalog_history_snapshot"] = "written"
    except (ImportError, OSError, ValueError, sqlite3.Error):
        outcome["desktop_catalog_history_snapshot"] = "unavailable"

    try:
        if metric_coverage_exporter is None:
            from tools.export_desktop_metric_coverage import export as metric_coverage_exporter
        if not callable(metric_coverage_exporter):
            raise ValueError("desktop_metric_coverage_exporter_invalid")
        metric_coverage_exporter()
        outcome["desktop_metric_coverage_snapshot"] = "written"
    except (ImportError, OSError, ValueError, sqlite3.Error):
        outcome["desktop_metric_coverage_snapshot"] = "unavailable"
    return outcome


def execute(now: datetime | None = None, *, single_round: bool = False) -> dict[str, object]:
    """Run only the contiguous, locally audited monitoring scope."""
    if type(single_round) is not bool:
        return {"status": "restricted", "error_code": "scheduled_round_policy_invalid",
                "monitoring_only": True, "formal_valuation": "disabled",
                "active_codes": [], "active_route_count": 0}
    in_window, error_code = after_close_window(now)
    if not in_window:
        return {
            "status": "restricted",
            "error_code": error_code,
            "monitoring_only": True,
            "formal_valuation": "disabled",
            "active_codes": [],
            "active_route_count": 0,
        }
    schedule = resolve()
    if schedule.get("status") != "ready":
        # No manual/backfill batch may bootstrap the daily scope.  Until a
        # same-date, scheduled first-five audit exists, the ordinary task owns
        # exactly that one initial monitoring batch.  The imported executor
        # retains its own window, entitlement, route, retry and value-free
        # desktop-projection gates; it never opens basic metrics or formal
        # valuation during the unaudited bootstrap batch.
        if schedule.get("error_code") == "first5_e2e_audit_missing_or_not_passed":
            from tools.run_first5_initial_monitoring import execute as execute_initial_first5
            return execute_initial_first5(now=now)

        # An audit-gated scope may be restricted after the close window.  That
        # must still be visible in the native shell: publishing the bounded,
        # DPAPI-authenticated *status* envelope lets the UI distinguish a
        # deliberate rollout hold from a missing local state.  It is not an
        # update attempt and cannot reach a provider, credential, market row,
        # metric or valuation table.
        restricted = dict(schedule)
        restricted["monitoring_only"] = True
        restricted["formal_valuation"] = "disabled"
        return publish_desktop_monitoring_status(restricted)
    active_codes = schedule.get("active_codes")
    if not isinstance(active_codes, list) or not active_codes or not all(isinstance(code, str) for code in active_codes):
        return {"status": "restricted", "error_code": "authorized_scope_invalid", "monitoring_only": True, "formal_valuation": "disabled"}

    # The ordinary task owns the full contiguous, already-audited scope on
    # every trading day.  A pending expansion cohort must never steal an
    # overlapping established identity from this batch: doing so would turn a
    # clean first-five daily run into a one-row batch whenever the expansion
    # task is later restricted.  Append-only protection remains in the worker;
    # expansion jobs need their own non-overlapping handoff protocol instead.
    execution_codes = list(active_codes)
    instant = now or datetime.now(timezone.utc)
    if instant.tzinfo is None:
        instant = instant.replace(tzinfo=timezone.utc)
    runner = DailyUpdateWorker()
    chain = verify_current_scheduled_chain(runner, execution_codes, instant)
    if chain is not None and chain.get('status') == 'blocked':
        return publish_desktop_monitoring_status(dict(chain, monitoring_only=True,
            formal_valuation='disabled', active_route_count=len(execution_codes)))
    completed_batch = existing_complete_current_batch(runner, execution_codes, instant) if chain is None else None
    if completed_batch is not None:
        outcome = {
            "status": "success",
            "batch_id": completed_batch,
            "success_count": len(execution_codes),
            "fail_count": 0,
            "current_price_batch_reused": True,
        }
    else:
        try:
            coverage = verified_chain_coverage(chain, execution_codes) if chain is not None else current_scope_coverage(runner, execution_codes, instant)
        except (ValueError, KeyError, TypeError):
            return publish_desktop_monitoring_status(dict(status='blocked', error_code='scheduled_chain_coverage_invalid',
                monitoring_only=True, formal_valuation='disabled', active_route_count=len(execution_codes)))
        missing_codes = coverage.get("missing_codes") if coverage is not None else execution_codes
        if not isinstance(missing_codes, list):
            missing_codes = execution_codes
        if not missing_codes and coverage is not None:
            batch_ids = coverage.get("batch_ids") or [""]
            outcome = {
                "status": "success",
                "batch_id": batch_ids[-1],
                "success_count": len(execution_codes),
                "fail_count": 0,
                "current_price_batch_reused": True,
                "current_price_batch_ids": batch_ids,
            }
        else:
            if single_round:
                # Natural hourly invocations already provide bounded retries.
                # Release the shared writer lease after this one attempt so
                # an empty source cannot occupy it during an hour of sleeps.
                # Preserve the same scheduled batch/receipt and pending-scope
                # audit; a partial attempt is still a failed daily update.
                outcome = runner.run_once(codes=missing_codes, mode="scheduled",
                                          retry_delay_minutes=None)
            else:
                outcome = runner.run_retry_cycle(codes=missing_codes, mode="scheduled")
            repaired_chain = verify_current_scheduled_chain(runner, execution_codes, instant)
            if repaired_chain is not None:
                try:
                    repaired = verified_chain_coverage(repaired_chain, execution_codes)
                except (ValueError, KeyError, TypeError):
                    return publish_desktop_monitoring_status(dict(outcome, status='blocked', error_code='scheduled_chain_repair_invalid',
                        monitoring_only=True, formal_valuation='disabled', active_route_count=len(execution_codes)))
            else:
                repaired = current_scope_coverage(runner, execution_codes, instant)
            if repaired is not None and not repaired.get("missing_codes"):
                outcome = dict(outcome)
                outcome.update({
                    "status": "success",
                    "success_count": len(execution_codes),
                    "fail_count": 0,
                    "current_price_repair_count": len(missing_codes),
                    "current_price_batch_ids": repaired.get("batch_ids", []),
                })
    # Cross-batch success needs an execution-bound proof for the desktop too.
    # A broad acceptance of every delayed batch would expose partial scopes.
    repaired_batches = outcome.get("current_price_batch_ids")
    if outcome.get("status") == "success" and isinstance(repaired_batches, list) and repaired_batches:
        try:
            from tools.cohort_projection import stage_binding
            stage_binding("scheduled", repaired_batches,
                          database=Path(getattr(runner, "db_path", worker_module.RUNTIME_DB)))
            outcome["current_price_scope_binding"] = "verified"
        except (ValueError, OSError, sqlite3.Error):
            outcome = dict(outcome, status="blocked", error_code="current_price_scope_binding_failed")
    # The worker must prove a clean result for the *entire* already-audited
    # scope before the desktop or a later recovery path can describe this
    # ordinary scheduled batch as successful.  The process exit code also
    # performs this check, but keeping the value-free outcome fail-closed is
    # essential: a partial result must not look successful to the local status
    # projection while Task Scheduler happens to return a non-zero exit code.
    if (
        outcome.get("status") != "success"
        or outcome.get("success_count") != len(execution_codes)
        or outcome.get("fail_count") != 0
    ):
        outcome = dict(outcome)
        outcome["status"] = "blocked"
        outcome["error_code"] = "authorized_scope_incomplete"

    # The first-five audit is intentionally scheduled after the ordinary close
    # run but before a potential historical recovery can consume its full
    # bounded retry window.  Once the current authorised scope is clean, publish
    # its status and receipt-bound market projection *before* starting any
    # older-date repair.  A later backfill failure must remain visible in its
    # own outcome, but it must never delay, replace, or relabel the completed
    # current-day first-five projection that the audit is entitled to inspect.
    # These two publishers are local-only and cannot affect the worker result,
    # source access, basic metrics, or the formal-valuation boundary.
    primary_projection_published = outcome.get("status") == "success"
    if primary_projection_published:
        outcome = publish_desktop_monitoring_market(publish_desktop_monitoring_status(outcome))

    history_now = now if now is not None else datetime.now(timezone.utc)
    outcome = recover_one_automatic_backfill(outcome, runner, execution_codes, history_now)
    # Basic fields retain a separate source, unit, variant, licence and receipt
    # gate.  The personal-local dailybasic admission is deliberately hash-pinned
    # to 000300.CSI and 000905.CSI; it runs only after the complete audited price
    # scope has succeeded.  It remains monitoring-only and cannot create a
    # formal valuation, score, percentile or recommendation.
    outcome = collect_admitted_basic_metrics(outcome, execution_codes, now=instant)
    # Explicit personal-local history authorization: bridge each successful
    # source day to the same immutable snapshots consumed by the chart.
    outcome = refresh_completed_metric_sources(outcome, execution_codes,
        Path(getattr(runner, "db_path", worker_module.RUNTIME_DB)),
        instant.astimezone(CHINA_STANDARD_TIME).date().isoformat())
    from tools.recover_basic_metric_gap import recover as recover_metric_gap
    outcome = recover_metric_gap(outcome,
        Path(getattr(runner, "db_path", worker_module.RUNTIME_DB)), execution_codes,
        instant.astimezone(CHINA_STANDARD_TIME).date().isoformat())
    # Daily research authorization added 2026-08-30. Project the real rows only
    # after the established source phase; do not change source/receipt checks,
    # advance a cohort, or disguise missing metrics as same-day valuations.
    from daily_valuation.sync import refresh_after_sync
    try:
        outcome["daily_research"] = refresh_after_sync(Path(getattr(runner, "db_path", worker_module.RUNTIME_DB)), execution_codes)
    except (sqlite3.Error, ValueError, OSError):
        outcome["daily_research"] = {"status": "failed", "error_code": "daily_materialization_failed"}
    outcome["monitoring_only"] = True
    outcome["formal_valuation"] = "disabled"
    outcome["active_route_count"] = len(active_codes)
    outcome["completed_cohorts"] = schedule["completed_cohorts"]
    if not primary_projection_published:
        outcome = publish_desktop_monitoring_market(publish_desktop_monitoring_status(outcome))
    return publish_desktop_retained_metric_observations(
        publish_desktop_runtime_metric_observations(
            publish_desktop_runtime_metric_coverage(
                publish_desktop_research_evidence(
                    publish_desktop_retained_history(outcome)
                )
            )
        )
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run only the locally audited Guanlan monitoring scope.")
    parser.add_argument("--execute", action="store_true", help="perform one local monitoring retry cycle")
    parser.add_argument("--acknowledge-monitoring-only", action="store_true")
    args = parser.parse_args(argv)
    if args.execute and not args.acknowledge_monitoring_only:
        parser.error("--execute requires --acknowledge-monitoring-only")
    result = execute() if args.execute else resolve()
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    # During execution, only a complete monitoring outcome may be reported as a successful task.
    # Resolver-only invocation may report ready, but every delayed, restricted, locked,
    # partial, or blocked execution must be visible to Task Scheduler as a failure.
    if args.execute:
        if result.get("status") != "success" or result.get("automatic_backfill_pending"):
            return 1
        # Price success alone is not a complete daily update when admitted
        # basic metrics were attempted but failed. Keep the price batch intact,
        # while making the overall task failure visible to Windows Scheduler.
        if "basic_metrics_monitoring" in result and result["basic_metrics_monitoring"] not in {"success", "not_attempted"}:
            return 1
        if "basic_metrics_recovery" in result:
            recovery = result["basic_metrics_recovery"]
            if not isinstance(recovery, dict) or recovery.get("status") not in {"complete", "not_needed"}:
                return 1
        # Once a stage has been attached, only its positive completion contract
        # is acceptable. Unknown/malformed states must not silently exit zero.
        for key, expected in (("daily_research", "materialized"), ("daily_source_refresh", "complete")):
            if key in result:
                stage = result[key]
                if not isinstance(stage, dict) or stage.get("status") != expected:
                    return 1
        for key in ("desktop_status_snapshot", "desktop_market_snapshot",
                    "desktop_history_coverage_snapshot", "desktop_catalog_history_snapshot",
                    "desktop_metric_coverage_snapshot",
                    "desktop_runtime_metric_coverage", "desktop_runtime_metric_observation_snapshot",
                    "desktop_retained_metric_observation_snapshot"):
            if key in result and result[key] != "written":
                return 1
        # The scheduled entry point always attaches the exact active scope to
        # an execution result.  A process-level success for fewer accepted
        # rows than that scope is not a usable batch: returning zero here would
        # let Task Scheduler hide the same incomplete run that the first-five
        # audit correctly rejects.  Keep resolver-only/legacy callers
        # compatible when they do not carry an active scope.
        active_route_count = result.get("active_route_count")
        if isinstance(active_route_count, int) and active_route_count > 0:
            return 0 if result.get("success_count") == active_route_count and result.get("fail_count") == 0 else 1
        return 0
    return 0 if result.get("status") == "ready" else 1


if __name__ == "__main__":
    raise SystemExit(main())
