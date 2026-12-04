"""Offline candidate: policy-bound, per-identity collection orchestration.

This module has NO production adapters, database/network/credential imports, or
CLI. Hooks are deliberately required: deployment must supply the existing
worker lease, complete receipt readback and current 299-scope verifier. It does
not issue a cohort PASS, a formal-valuation permission, or a financial write.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import hashlib
import json
import re
from typing import Callable, ContextManager, Mapping

MODE = "per-index-current-v1"
HISTORY_MODE = "per-index-history-v1"
SCHEMA = "guanlan.per-index-collection-policy.v1"
UTC8 = timezone(timedelta(hours=8))
_CAPABILITY = object()
_SHA = re.compile(r"^[a-f0-9]{64}$")
_CODE = re.compile(r"^[A-Z0-9]+\.(CSI|SH|SZ)$")
_REJECT = frozenset({"930903", "930903CSI", "930903SH", "930903SZ", "930903CN", "CSI930903"})
_KEYS = frozenset({
    "schema", "mode", "enabled", "effective_from", "effective_until",
    "authorization_id", "scope_sha256", "routes_sha256", "base_bundle_sha256",
    "legacy_rollout_sha256", "scheduled_owner_codes", "route_count",
    "max_attempts_per_run", "max_runtime_seconds", "monitoring_only", "metrics_enabled", "formal_valuation_enabled",
    "export_enabled", "commercial_service_enabled", "cohort_promotion_enabled",
    "quarantined_codes",
    "history_enabled", "history_mode", "history_window_days",
    "max_history_attempts_per_run", "max_history_runtime_seconds",
})
_ROUTE_ERRORS = frozenset({
    "identity_mismatch", "receipt_canonical_mismatch", "receipt_provider_mismatch",
    "variant_not_pr", "receipt_fields_unverified", "units_unverified",
    "receipt_unit_mismatch", "response_rows_unverified", "receipt_source_control_mismatch",
    "receipt_api_control_mismatch", "receipt_parser_control_mismatch", "numeric_value_invalid",
    "duplicate_target_date", "future_trade_date", "receipt_target_date_mismatch",
    "receipt_actual_date_mismatch", "target_point_missing_or_invalid",
})
_EMPTY_ERRORS = frozenset({"provider_empty_response"})
_TRANSIENT_ERRORS = frozenset({"source_exception", "network_or_parse_error"})
_GLOBAL_ERRORS = frozenset({"license_unverified", "lease_renewal_failed", "update_lock_held",
    "index_transaction_failed", "batch_aborted", "tushare_credential_missing",
    "trade_calendar_unverified", "market_closed_or_unverified", "route_not_authorized",
    "monitoring_scope_invalid", "monitoring_scope_unavailable", "monitoring_route_manifest_invalid",
    "collection_policy_gate_failed", "collection_lane_owns_scope_or_policy_unavailable"})


class Rejected(ValueError):
    pass


def normalized(code: str) -> str:
    return "".join(ch for ch in str(code).upper() if ch.isalnum())


def check_codes(codes: tuple[str, ...]) -> None:
    # Must be invoked before authority/DB/credential/source callbacks.
    if any(normalized(code) in _REJECT for code in codes):
        raise Rejected("hard_rejected_930903_variant")
    if len(codes) != len(set(codes)) or any(not _CODE.fullmatch(code) for code in codes):
        raise Rejected("collection_identity_invalid")


def digest(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise Rejected("collection_policy_duplicate_key")
        result[key] = value
    return result


def _instant(value: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (ValueError, TypeError, AttributeError):
        raise Rejected("collection_policy_time_invalid") from None
    if parsed.tzinfo is None:
        raise Rejected("collection_policy_time_invalid")
    return parsed


@dataclass(frozen=True)
class Authority:
    """Trusted adapter result, not input parsed from the collection policy.

    The production adapter must run verify_monitoring_300_scope + strict route
    verifier and existing audited-scope resolver. No source calls are needed.
    """
    routes: tuple[tuple[str, str], ...]
    scheduled_codes: tuple[str, ...]
    authorization_id: str
    scope_sha256: str
    routes_sha256: str
    base_bundle_sha256: str
    legacy_rollout_sha256: str
    evidence_id: str
    entitled: bool


@dataclass(frozen=True)
class Policy:
    sha256: str
    raw: bytes
    owned_codes: tuple[str, ...]
    max_attempts: int
    max_runtime_seconds: int
    quarantined: tuple[tuple[str, str], ...]
    authority: Authority
    history_enabled: bool
    max_history_attempts: int
    max_history_runtime_seconds: int


def verify_policy(raw: bytes, anchor: str, authority: Authority, now: datetime) -> Policy:
    if len(raw) > 128 * 1024 or not _SHA.fullmatch(anchor) or digest(raw) != anchor:
        raise Rejected("collection_policy_hash_invalid")
    try:
        body = json.loads(raw, object_pairs_hook=_pairs)
    except (UnicodeError, json.JSONDecodeError):
        raise Rejected("collection_policy_invalid") from None
    if not isinstance(body, dict) or set(body) != _KEYS:
        raise Rejected("collection_policy_fields_invalid")
    if (body["schema"] != SCHEMA or body["mode"] != MODE or body["enabled"] is not True
            or body["monitoring_only"] is not True
            or any(body[k] is not False for k in ("metrics_enabled", "formal_valuation_enabled",
                       "export_enabled", "commercial_service_enabled", "cohort_promotion_enabled"))):
        raise Rejected("collection_policy_flags_invalid")
    if now.tzinfo is None or not _instant(body["effective_from"]) <= now < _instant(body["effective_until"]):
        raise Rejected("collection_policy_expired_or_not_effective")
    codes = tuple(code for code, _ in authority.routes)
    check_codes(codes)
    if (not authority.entitled or not authority.evidence_id or len(codes) != 299
            or type(body["route_count"]) is not int or body["route_count"] != 299
            or len(set(provider for _, provider in authority.routes)) != 299):
        raise Rejected("collection_authority_invalid")
    for key in ("scope_sha256", "routes_sha256", "base_bundle_sha256", "legacy_rollout_sha256"):
        if not isinstance(body[key], str) or not _SHA.fullmatch(body[key]) or body[key] != getattr(authority, key):
            raise Rejected("collection_authority_binding_invalid")
    if body["authorization_id"] != authority.authorization_id:
        raise Rejected("collection_authority_binding_invalid")
    scheduled = body["scheduled_owner_codes"]
    if (not isinstance(scheduled, list) or not scheduled or not all(isinstance(c, str) for c in scheduled)
            or tuple(scheduled) != authority.scheduled_codes or len(set(scheduled)) != len(scheduled)
            or not set(scheduled) <= set(codes)):
        raise Rejected("collection_ownership_changed")
    budget = body["max_attempts_per_run"]
    if type(budget) is not int or not 1 <= budget <= 299:
        raise Rejected("collection_budget_invalid")
    runtime = body["max_runtime_seconds"]
    if type(runtime) is not int or not 1 <= runtime <= 3600:
        raise Rejected("collection_runtime_budget_invalid")
    if (type(body["history_enabled"]) is not bool or body["history_mode"] != HISTORY_MODE
            or type(body["history_window_days"]) is not int or body["history_window_days"] != 31
            or type(body["max_history_attempts_per_run"]) is not int
            or not 1 <= body["max_history_attempts_per_run"] <= 60
            or type(body["max_history_runtime_seconds"]) is not int
            or not 1 <= body["max_history_runtime_seconds"] <= 600):
        raise Rejected("collection_history_policy_invalid")
    owned = tuple(code for code in codes if code not in scheduled)
    holds = body["quarantined_codes"]
    if (not isinstance(holds, dict) or not set(holds) <= set(owned)
            or any(v not in {"identity_review", "calendar_review", "definition_review"} for v in holds.values())):
        raise Rejected("collection_quarantine_invalid")
    return Policy(anchor, raw, owned, budget, runtime, tuple(sorted(holds.items())), authority,
                  body["history_enabled"], body["max_history_attempts_per_run"],
                  body["max_history_runtime_seconds"])


@dataclass(frozen=True)
class Existing:
    """Returned by a complete independent receipt->item->price->batch audit."""
    state: str  # missing, accepted, invalid
    data_date: str = ""
    batch_id: str = ""
    receipt_digest: str = ""
    batch_mode: str = ""


@dataclass(frozen=True)
class Attempt:
    count: int = 0
    last_attempt_at: datetime | None = None
    next_attempt_at: datetime | None = None


@dataclass(frozen=True)
class Permit:
    policy_sha256: str
    mode: str
    code: str
    provider_code: str
    target: str
    run_id: str
    lease_owner_id: str
    _capability: object
    as_of_date: str = ""


def require_worker_permit(permit: object, *, mode: str, codes: tuple[str, ...],
                          target: str, lease_owner_id: str, policy_sha256: str) -> None:
    """Accidental-misuse gate, NOT a sandbox or substitute for worker source gates."""
    check_codes(codes)
    if (not isinstance(permit, Permit) or permit._capability is not _CAPABILITY
            or mode not in {MODE, HISTORY_MODE} or permit.mode != mode or codes != (permit.code,)
            or target != permit.target or not lease_owner_id or lease_owner_id != permit.lease_owner_id
            or policy_sha256 != permit.policy_sha256 or not permit.run_id):
        raise Rejected("collection_worker_permit_invalid")


@dataclass(frozen=True)
class Hooks:
    authority: Callable[[], Authority]
    clock: Callable[[], datetime]
    calendar_open: Callable[[str], bool]
    lease: Callable[[], ContextManager[str]]
    existing: Callable[[str, str], Existing]
    attempt: Callable[[str, str], Attempt]
    worker: Callable[[str, str, Permit], Mapping[str, object]]
    checkpoint: Callable[[dict], None]
    renew: Callable[[str], None]


def _valid_existing(value: Existing, target: str) -> bool:
    return (isinstance(value, Existing) and value.state == "accepted" and value.data_date == target
            and bool(value.batch_id) and bool(_SHA.fullmatch(value.receipt_digest)))


def _check_window(now: datetime, target: str) -> None:
    if (now.tzinfo is None or target != now.astimezone(UTC8).strftime("%Y%m%d")
            or now.astimezone(UTC8).weekday() >= 5 or now.astimezone(UTC8).hour < 16):
        raise Rejected("collection_target_or_window_invalid")


def check_history_window(now: datetime, target: str, as_of_date: str) -> None:
    """One exact historical day within the preceding 31 natural days.

    The frozen as-of date also stops a historical continuation at midnight;
    merely staying inside a rolling 31-day window is insufficient.
    """
    _check_window(now, as_of_date)
    try:
        if not isinstance(target, str) or not re.fullmatch(r"[0-9]{8}", target):
            raise ValueError("date")
        historical = datetime.strptime(target, "%Y%m%d").date()
        current = now.astimezone(UTC8).date()
    except (ValueError, TypeError):
        raise Rejected("collection_history_date_invalid") from None
    if not current - timedelta(days=31) <= historical < current:
        raise Rejected("collection_history_date_out_of_range")


def execute(policy: Policy, target: str, run_id: str, hooks: Hooks,
            requested_codes: tuple[str, ...] | None = None) -> dict:
    return _execute(policy, target, run_id, hooks, requested_codes, MODE, target)


def execute_history(policy: Policy, target: str, as_of_date: str, run_id: str, hooks: Hooks,
                    requested_codes: tuple[str, ...]) -> dict:
    if not policy.history_enabled:
        raise Rejected("collection_history_disabled")
    return _execute(policy, target, run_id, hooks, requested_codes, HISTORY_MODE, as_of_date)


def _execute(policy: Policy, target: str, run_id: str, hooks: Hooks,
             requested_codes: tuple[str, ...] | None, mode: str, as_of_date: str) -> dict:
    """Serial identity isolation under the original global worker lease.

    The worker adapter MUST call original run_once for ONE code with MODE and
    the same lease owner, retaining original route/receipt/license/numeric
    checks. Progress contains no prices and is never a cohort audit envelope.
    """
    chosen = policy.owned_codes if requested_codes is None else requested_codes
    check_codes(chosen)
    if not chosen or not set(chosen) <= set(policy.owned_codes):
        raise Rejected("collection_route_not_owned")
    if not run_id or len(run_id) > 96 or not re.fullmatch(r"[A-Za-z0-9-]+", run_id):
        raise Rejected("collection_run_id_invalid")
    now = hooks.clock()
    def window(instant):
        if mode == HISTORY_MODE:
            check_history_window(instant, target, as_of_date)
        else:
            _check_window(instant, target)
    window(now)
    current_policy = verify_policy(policy.raw, policy.sha256, hooks.authority(), now)
    if current_policy != policy:
        raise Rejected("collection_policy_changed")
    if not hooks.calendar_open(target):
        raise Rejected("collection_calendar_unverified_or_closed")
    result = {"schema": "guanlan.per-index-collection-run.v1", "run_id": run_id,
              "policy_sha256": policy.sha256, "mode": mode, "target_trade_date": target,
              "owned_route_count": len(policy.owned_codes), "selected_route_count": len(chosen),
              "status": "running", "data_complete": False, "cohort_promotion": False,
              "formal_valuation": False, "records": [], "worker_attempts": 0}
    records: dict[str, dict] = {}
    terminal_error = ""
    holds = dict(policy.quarantined)
    max_attempts = policy.max_history_attempts if mode == HISTORY_MODE else policy.max_attempts
    max_runtime = policy.max_history_runtime_seconds if mode == HISTORY_MODE else policy.max_runtime_seconds

    def checkpoint() -> None:
        result["records"] = [dict(records[code]) for code in chosen if code in records]
        hooks.checkpoint(json.loads(json.dumps(result)))

    def validate_live(lease_owner: str | None = None) -> datetime:
        instant = hooks.clock()
        window(instant)
        if instant < now:
            raise Rejected("collection_clock_moved_backwards")
        if verify_policy(policy.raw, policy.sha256, hooks.authority(), instant) != policy:
            raise Rejected("collection_policy_changed")
        if lease_owner is not None:
            hooks.renew(lease_owner)
        return instant

    try:
        with hooks.lease() as lease_owner:
            if not isinstance(lease_owner, str) or not lease_owner:
                raise Rejected("collection_lease_unavailable")
            # Persist the immutable plan before any new provider request.
            checkpoint()
            queue = []
            for code in chosen:
                validate_live(lease_owner)
                if code in holds:
                    records[code] = {"code": code, "state": "quarantined", "reason": holds[code]}
                    continue
                old = hooks.existing(code, target)
                validate_live(lease_owner)
                if not isinstance(old, Existing):
                    raise Rejected("collection_existing_adapter_invalid")
                if _valid_existing(old, target):
                    records[code] = {"code": code, "state": "already_present", "data_date": target,
                                     "batch_id": old.batch_id, "receipt_digest": old.receipt_digest}
                elif old.state != "missing":
                    records[code] = {"code": code, "state": "quarantined",
                                     "reason": "existing_evidence_unverified"}
                else:
                    prior = hooks.attempt(code, target)
                    if (not isinstance(prior, Attempt) or type(prior.count) is not int or prior.count < 0
                            or any(t is not None and t.tzinfo is None
                                   for t in (prior.last_attempt_at, prior.next_attempt_at))):
                        raise Rejected("collection_attempt_adapter_invalid")
                    if prior.last_attempt_at is not None and prior.last_attempt_at > now:
                        raise Rejected("collection_attempt_in_future")
                    if prior.next_attempt_at is not None and now < prior.next_attempt_at:
                        records[code] = {"code": code, "state": "deferred", "reason": "cooldown"}
                    else:
                        queue.append((prior.count, prior.last_attempt_at or datetime.min.replace(tzinfo=timezone.utc), code))
            for _, _, code in sorted(queue):
                if result["worker_attempts"] >= max_attempts:
                    records[code] = {"code": code, "state": "deferred", "reason": "budget"}
                    continue
                instant = validate_live(lease_owner)
                if (instant - now).total_seconds() >= max_runtime:
                    records[code] = {"code": code, "state": "deferred", "reason": "runtime_budget"}
                    continue
                # Recheck under the same lease immediately before this code.
                old = hooks.existing(code, target)
                validate_live(lease_owner)
                if _valid_existing(old, target):
                    records[code] = {"code": code, "state": "already_present", "data_date": target,
                                     "batch_id": old.batch_id, "receipt_digest": old.receipt_digest}
                    checkpoint()
                    continue
                if old.state != "missing":
                    records[code] = {"code": code, "state": "quarantined", "reason": "existing_evidence_unverified"}
                    checkpoint()
                    continue
                permit = Permit(policy.sha256, mode, code, dict(policy.authority.routes)[code],
                                target, run_id, lease_owner, _CAPABILITY, as_of_date)
                require_worker_permit(permit, mode=mode, codes=(code,), target=target,
                                      lease_owner_id=lease_owner, policy_sha256=policy.sha256)
                result["worker_attempts"] += 1
                # If the worker commits and this process loses authority before
                # readback, preserve a real attempted-but-unverified state.
                # Never call this not_attempted or fabricate accepted status.
                records[code] = {"code": code, "state": "global_stop",
                                 "reason": "collection_worker_result_unverified"}
                answer = hooks.worker(code, target, permit)
                if not isinstance(answer, Mapping):
                    raise Rejected("collection_worker_result_invalid")
                error = str(answer.get("error_code") or "")
                if answer.get("status") == "success":
                    readback = hooks.existing(code, target)
                    validate_live(lease_owner)
                    if (type(answer.get("success_count")) is not int or type(answer.get("fail_count")) is not int
                            or answer.get("success_count") != 1 or answer.get("fail_count") != 0
                            or error
                            or not _valid_existing(readback, target) or readback.batch_mode != mode
                            or readback.batch_id != answer.get("batch_id")):
                        raise Rejected("collection_accepted_readback_failed")
                    records[code] = {"code": code, "state": "newly_accepted", "data_date": target,
                                     "batch_id": readback.batch_id, "receipt_digest": readback.receipt_digest}
                elif error in _EMPTY_ERRORS:
                    records[code] = {"code": code, "state": "empty", "reason": error,
                                     "batch_id": str(answer.get("batch_id") or "")}
                elif error in _ROUTE_ERRORS:
                    records[code] = {"code": code, "state": "quarantined", "reason": error,
                                     "batch_id": str(answer.get("batch_id") or "")}
                elif error in _TRANSIENT_ERRORS:
                    records[code] = {"code": code, "state": "source_delayed", "reason": error,
                                     "batch_id": str(answer.get("batch_id") or "")}
                else:
                    safe_error = error if error in _GLOBAL_ERRORS else "unknown_worker_failure"
                    records[code] = {"code": code, "state": "global_stop", "reason": safe_error}
                    raise Rejected(safe_error)
                checkpoint()
            validate_live(lease_owner)
    except Exception as exc:
        terminal_error = str(exc) if isinstance(exc, Rejected) else "collection_adapter_failed"
    for code in chosen:
        records.setdefault(code, {"code": code, "state": "not_attempted", "reason": terminal_error})
    result["records"] = [records[code] for code in chosen]
    result["status"] = "blocked" if terminal_error else "scan_complete"
    result["error_code"] = terminal_error
    states = {record["state"] for record in records.values()}
    result["data_complete"] = (not terminal_error and len(chosen) == len(policy.owned_codes)
                               and states <= {"already_present", "newly_accepted"})
    result["counts"] = {state: sum(r["state"] == state for r in records.values()) for state in sorted(states)}
    try:
        if not terminal_error:
            validate_live()
        checkpoint()
    except Exception:
        result["status"] = "blocked"
        result["error_code"] = "collection_checkpoint_failed"
        result["data_complete"] = False
    return result
