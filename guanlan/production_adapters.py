"""Reviewed installation adapter. No CLI; requires the exact installed policy.

Intended destination: E:/观澜指数估值软件/guanlan/production_adapters.py.
Staging copies refuse write execution. The policy digest is pinned as part of
the atomic reviewed release; missing, changed or expired policy fails closed.
"""
from __future__ import annotations

from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import sqlite3
import uuid

from collection_lane import (Authority, Hooks, MODE, HISTORY_MODE, Policy, Rejected, UTC8,
                             check_codes, check_history_window, execute, execute_history, verify_policy)
from collection_history import select_history_day
from collection_progress import CheckpointStore
from collection_readback import attempt_from_records, read_attempt, read_existing

ROOT = Path("E:/观澜指数估值软件/guanlan")
POLICY_FILE = ROOT / "data/monitoring_300_collection_plan.v1.json"
POLICY_SHA256 = "98d3ee17e7daf94b14862599b5f33274861622b319505dbd61b010cd13af3de1"


_SAFE_PREFLIGHT_ERRORS = frozenset({
    "collection_candidate_not_installed", "collection_policy_not_enabled",
    "collection_preflight_policy_failed", "collection_worker_adapter_not_installed",
    "collection_preflight_worker_failed", "collection_required_readback_index_missing",
    "collection_preflight_database_unreadable", "collection_preflight_database_failed",
    "collection_preflight_calendar_missing", "collection_preflight_calendar_unverified",
    "collection_preflight_calendar_unreadable", "collection_preflight_calendar_adapter_failed",
    "collection_preflight_calendar_closed", "collection_target_or_window_invalid",
    "collection_policy_changed", "collection_source_authority_unavailable",
    "collection_scheduled_ownership_unavailable", "collection_route_not_owned",
    "collection_identity_invalid", "hard_rejected_930903_variant",
})


def safe_preflight_error(exc: Exception) -> str:
    """Only exact, local fixed enums may escape into the scheduled receipt.

    Do not stringify exceptions: SQL, paths and provider/credential payloads can
    be carried by arbitrary exception messages (including Rejected instances).
    The prefix identifies the failing preflight without adding receipt fields.
    """
    value = exc.args[0] if type(exc) is Rejected and len(exc.args) == 1 else None
    return value if type(value) is str and value in _SAFE_PREFLIGHT_ERRORS else "staged_rollout_exception"


def _calendar_preflight(target: str) -> bool:
    """Read the original receipt-bound calendar; never fetch or repair here."""
    try:
        if type(target) is not str or len(target) != 8 or not target.isascii() or not target.isdigit():
            raise ValueError
        day = date.fromisoformat(target[:4] + "-" + target[4:6] + "-" + target[6:])
    except ValueError:
        raise Rejected("collection_target_or_window_invalid") from None
    try:
        from daily_valuation.price_history_snapshot import calendar_days
    except Exception:
        raise Rejected("collection_preflight_calendar_adapter_failed") from None
    db = None
    try:
        try:
            db = _read_connection()
            days = calendar_days(db, day, day)
        finally:
            if db is not None:
                db.close()
    except (sqlite3.Error, OSError):
        raise Rejected("collection_preflight_calendar_unreadable") from None
    except ValueError as exc:
        # The original complete-calendar validator emits this exact code when
        # the requested day is absent. All malformed receipt variants stay shut.
        if len(exc.args) == 1 and type(exc.args[0]) is str and exc.args[0] == "calendar_response_incomplete":
            raise Rejected("collection_preflight_calendar_missing") from None
        raise Rejected("collection_preflight_calendar_unverified") from None
    except Exception:
        raise Rejected("collection_preflight_calendar_adapter_failed") from None
    if target not in days:
        raise Rejected("collection_preflight_calendar_closed")
    return True


def _hash(relative: str) -> str:
    return hashlib.sha256((ROOT / relative).read_bytes()).hexdigest()


def current_authority(now: datetime | None = None) -> Authority:
    from monitoring_scope_evidence import load_monitoring_routes, verify_monitoring_300_scope
    from tools.resolve_authorized_monitoring_schedule import resolve
    verdict = verify_monitoring_300_scope(now or datetime.now(timezone.utc))
    routes, error = load_monitoring_routes()
    if error or verdict.license_status != "tushare_entitled" or not verdict.evidence_id:
        raise Rejected("collection_source_authority_unavailable")
    active = resolve()
    if active.get("status") != "ready":
        raise Rejected("collection_scheduled_ownership_unavailable")
    scope = json.loads((ROOT / "data/tushare_monitoring_300_scope.v1.json").read_bytes())
    return Authority(tuple((code, str(routes[code]["provider_code"])) for code in sorted(routes)),
                     tuple(active["active_codes"]), str(scope["authorization_id"]),
                     _hash("data/tushare_monitoring_300_scope.v1.json"),
                     _hash("data/monitoring_300_index_routes.v1.json"),
                     _hash("data/first5_tushare_license_bundle.v1.json"),
                     _hash("data/monitoring_300_rollout_plan.v1.json"),
                     verdict.evidence_id, True)


def active_policy(now: datetime | None = None) -> Policy | None:
    """Absent + no release pin keeps v1; present/missing-but-pinned corruption BLOCKs."""
    if not POLICY_FILE.exists() and not POLICY_SHA256:
        return None
    if not POLICY_SHA256 or not POLICY_FILE.is_file() or POLICY_FILE.stat().st_size > 128 * 1024:
        raise Rejected("collection_policy_installation_incomplete")
    instant = now or datetime.now(timezone.utc)
    return verify_policy(POLICY_FILE.read_bytes(), POLICY_SHA256, current_authority(instant), instant)


def legacy_collection_guard(codes: tuple[str, ...], now: datetime | None = None) -> None:
    """Call from legacy candidate entry before source/worker use. No ownership fallback."""
    check_codes(codes)
    policy = active_policy(now)
    if policy and not codes:
        # Legacy None means the fixed first five; [] means no codes. Require
        # explicit ownership under v2; absent policy preserves old behavior.
        raise Rejected("collection_explicit_scope_required")
    if policy and set(codes) & set(policy.owned_codes):
        raise Rejected("collection_lane_owns_scope")


def validate_current_worker_call(permit, mode, codes, target, lease_owner_id) -> None:
    """Worker guard both before DB/source access AND before new-mode acceptance."""
    from collection_lane import require_worker_permit
    check_codes(tuple(codes or ()))
    policy = active_policy()
    if policy is None:
        raise Rejected("collection_policy_not_enabled")
    today = datetime.now(timezone.utc).astimezone(UTC8)
    if mode == HISTORY_MODE:
        if not policy.history_enabled:
            raise Rejected("collection_history_disabled")
        check_history_window(today, target, getattr(permit, "as_of_date", ""))
    elif mode != MODE or target != today.strftime("%Y%m%d") or today.weekday() >= 5 or today.hour < 16:
        raise Rejected("collection_target_or_window_invalid")
    if tuple(codes or ()) != (getattr(permit, "code", None),) or not set(codes) <= set(policy.owned_codes):
        raise Rejected("collection_route_not_owned")
    if set(codes) & dict(policy.quarantined).keys():
        raise Rejected("collection_route_quarantined")
    require_worker_permit(permit, mode=mode, codes=tuple(codes), target=target,
                          lease_owner_id=lease_owner_id, policy_sha256=policy.sha256)


def _read_connection():
    connection = sqlite3.connect((ROOT / "data/guanlan_mvp.db").as_uri() + "?mode=ro", uri=True, timeout=5)
    try:
        connection.execute("PRAGMA query_only=ON")
    except BaseException:
        # Ownership is not transferred to the caller until setup succeeds.
        # Close here even when setup is interrupted before its assignment.
        connection.close()
        raise
    return connection


def _assert_readback_indexes(connection) -> None:
    # Without these two indexes a 299-identity readback scans million-row price
    # history repeatedly while holding the writer lease. Install them in the
    # separate reviewed schema migration, never lazily from this RO callback.
    for table in ("index_daily", "source_receipt"):
        indexes = connection.execute(f"PRAGMA index_list({table})").fetchall()
        if not any(connection.execute("SELECT 1 FROM pragma_index_info(?) WHERE seqno=0 AND name='batch_id'",
                                      (row[1],)).fetchone() for row in indexes):
            raise Rejected("collection_required_readback_index_missing")


def _history_plan(policy, instant, codes):
    from daily_valuation.price_history_snapshot import calendar_days
    local = instant.astimezone(UTC8).date()
    start, end = local - timedelta(days=31), local - timedelta(days=1)
    db = _read_connection()
    try:
        days = tuple(sorted(calendar_days(db, start, end)))
        placeholders = ','.join('?' for _ in codes)
        bounds = (start.strftime("%Y%m%d"), end.strftime("%Y%m%d"), *codes)
        # All occupied slots are protected, including unverified legacy rows.
        # Presence is NOT receipt acceptance or historical completeness.
        occupied = frozenset((str(code), str(day)) for code, day in db.execute(
            f"SELECT code,trade_date FROM index_daily WHERE trade_date BETWEEN ? AND ? AND code IN ({placeholders})",
            bounds) if str(day) in days)
        records = {}
        for code, day, stamp, error, mode, count in db.execute(
                "SELECT i.code,i.target_trade_date,i.updated_at,i.error_code,b.mode,i.attempt_count "
                "FROM daily_update_items i JOIN daily_update_batches b ON b.batch_id=i.batch_id "
                f"WHERE i.target_trade_date BETWEEN ? AND ? AND i.code IN ({placeholders})", bounds):
            if str(day) in days:
                records.setdefault((str(code), str(day)), []).append((stamp, error, mode, count))
        attempts = {key: attempt_from_records(rows) for key, rows in records.items()}
    finally:
        db.close()
    return select_history_day(policy, instant, days, occupied, attempts, tuple(codes))


def execute_production(now: datetime | None = None, *, requested_codes: tuple[str, ...] | None = None,
                       include_history: bool = True) -> dict:
    if requested_codes is not None:
        check_codes(requested_codes)
    if Path(__file__).resolve().parent != ROOT.resolve():
        raise Rejected("collection_candidate_not_installed")
    try:
        policy = active_policy(now)
    except Exception:
        raise Rejected("collection_preflight_policy_failed") from None
    if policy is None:
        raise Rejected("collection_policy_not_enabled")
    try:
        import guanlan_update_worker as worker
    except Exception:
        raise Rejected("collection_preflight_worker_failed") from None
    if (getattr(worker, "COLLECTION_CURRENT_MODE", None) != MODE
            or getattr(worker, "COLLECTION_HISTORY_MODE", None) != HISTORY_MODE):
        raise Rejected("collection_worker_adapter_not_installed")
    connection = None
    try:
        try:
            connection = _read_connection()
            _assert_readback_indexes(connection)
        finally:
            if connection is not None:
                connection.close()
    except Rejected:
        raise
    except (sqlite3.Error, OSError):
        raise Rejected("collection_preflight_database_unreadable") from None
    except Exception:
        raise Rejected("collection_preflight_database_failed") from None
    try:
        runner = worker.DailyUpdateWorker()
    except Exception:
        raise Rejected("collection_preflight_worker_failed") from None

    @contextmanager
    def lease():
        # Preserve the installed worker's naive local lease clock convention.
        # No sleeps, stealing, forced expiry or parallel writer lease.
        db = worker.runtime_connection()
        owner_id = str(uuid.uuid4())
        acquired = False
        try:
            acquired = worker._acquire_lock(db, owner_id, worker._utc_now())
            if not acquired:
                raise Rejected("collection_lease_unavailable")
        finally:
            db.close()
        try:
            yield owner_id
        finally:
            if acquired:
                db = worker.runtime_connection()
                try:
                    worker._release_lock(db, owner_id)
                finally:
                    db.close()

    def existing(code, target):
        db = _read_connection()
        try:
            return read_existing(db, code, target, worker)
        finally:
            db.close()

    def attempted(code, requested_day):
        db = _read_connection()
        try:
            # Outer target is the frozen current-day run date. History uses
            # the same hook with an earlier requested_day, retaining 24h.
            return read_attempt(db, code, requested_day, as_of_date=target)
        finally:
            db.close()

    def renew(owner):
        db = worker.runtime_connection()
        try:
            if not worker._renew_lock(db, owner, worker._utc_now()):
                raise Rejected("collection_lease_lost")
        finally:
            db.close()

    def calendar(target):
        # Local preflight only; native worker still verifies the exact calendar
        # response under the same original lease before each price request.
        return _calendar_preflight(target)

    def write(code, target, permit):
        validate_current_worker_call(permit, permit.mode, (code,), target, permit.lease_owner_id)
        return runner.run_once(target, [code], mode=permit.mode, retry_delay_minutes=None,
                               lease_owner_id=permit.lease_owner_id, collection_permit=permit)

    checkpoint = CheckpointStore(ROOT / "runtime/monitoring_audit/per_index_collection", policy.sha256, policy.owned_codes)
    run_id = str(uuid.uuid4())
    target = (now or datetime.now(timezone.utc)).astimezone(UTC8).strftime("%Y%m%d")
    hooks = Hooks(current_authority, lambda: datetime.now(timezone.utc), calendar, lease,
                  existing, attempted, write, checkpoint.save, renew)
    outcome = execute(policy, target, run_id, hooks, requested_codes)
    history = {"status": "disabled" if not policy.history_enabled or not include_history else "not_attempted"}
    if outcome.get("status") == "scan_complete" and policy.history_enabled and include_history:
        try:
            instant = datetime.now(timezone.utc)
            if instant.astimezone(UTC8).strftime("%Y%m%d") != target:
                raise Rejected("collection_target_or_window_invalid")
            # The history planner has no provider activity or long read transaction.
            history = _history_plan(policy, instant, requested_codes or policy.owned_codes)
            if history["status"] == "ready":
                history_run = execute_history(policy, history["target_trade_date"], target, str(uuid.uuid4()),
                                              hooks, history["requested_codes"])
                history = {**history, "status": history_run["status"], "run": history_run}
        except Exception as exc:
            history = {"status": "blocked", "error_code": str(exc) if isinstance(exc, Rejected)
                       else "collection_history_adapter_failed"}
    # Reuse existing best-effort projection functions without modifying their
    # result semantics. These are local exports, not provider calls. The staged
    # wrapper still owns runtime-bin/AppX publication and scheduled receipts.
    from tools.run_authorized_after_close_monitoring import (
        publish_desktop_monitoring_market, publish_desktop_monitoring_status,
        publish_desktop_retained_history)
    projection = publish_desktop_retained_history(publish_desktop_monitoring_market(publish_desktop_monitoring_status({})))
    counts = outcome.get("counts", {})
    history_run = history.get("run", {})
    history_counts = history_run.get("counts", {})
    result = {**outcome, **projection, "monitoring_only": True,
            "formal_valuation": "disabled", "scheduled_per_index_collection": True,
            "collection_run_id": outcome["run_id"], "collection_policy_sha256": policy.sha256,
            "collection_scan_status": outcome["status"], "collection_data_complete": outcome["data_complete"],
            "collection_owned_route_count": outcome["owned_route_count"],
            "collection_selected_route_count": outcome["selected_route_count"],
            "collection_attempt_count": outcome["worker_attempts"],
            "collection_newly_accepted_count": counts.get("newly_accepted", 0),
            "collection_already_present_count": counts.get("already_present", 0),
            "collection_empty_count": counts.get("empty", 0),
            "collection_quarantined_count": counts.get("quarantined", 0),
            "collection_deferred_count": counts.get("deferred", 0),
            "collection_source_delayed_count": counts.get("source_delayed", 0),
            "collection_not_attempted_count": counts.get("not_attempted", 0),
            "collection_history_status": history["status"],
            "collection_history_run_id": history_run.get("run_id", ""),
            "collection_history_trade_date": history.get("target_trade_date", ""),
            "collection_history_attempt_count": history_run.get("worker_attempts", 0),
            "collection_history_newly_accepted_count": history_counts.get("newly_accepted", 0),
            "collection_history_already_present_count": history_counts.get("already_present", 0),
            "collection_history_empty_count": history_counts.get("empty", 0),
            "collection_history_quarantined_count": history_counts.get("quarantined", 0),
            "collection_history_deferred_count": history_counts.get("deferred", 0)}
    # A historical fault is operational failure, not a rewrite of the valid
    # current-day checkpoint/counters. The task must expose the separate fault.
    if history["status"] == "blocked":
        result["status"] = "blocked"
        result["error_code"] = "collection_history_incomplete"
    return result
