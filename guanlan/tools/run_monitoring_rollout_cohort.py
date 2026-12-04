"""Audit-gated, monitoring-only execution gate for one 300-directory cohort.

The ordinary daily task keeps the largest already-audited scope. A separate
after-close dispatcher may use this verifier to start exactly one pending
cohort. It never enables formal valuation, metrics, exports, or commercial
service.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from guanlan_update_worker import DailyUpdateWorker
from monitoring_scope_evidence import load_monitoring_routes, verify_monitoring_300_scope
from tools import audit_first5_monitoring_batch


PLAN = ROOT / "data" / "monitoring_300_rollout_plan.v1.json"
SCOPE = ROOT / "data" / "tushare_monitoring_300_scope.v1.json"
ROUTES = ROOT / "data" / "monitoring_300_index_routes.v1.json"
AUDIT_DIRECTORY = ROOT / "runtime" / "monitoring_audit"
DATE = re.compile(r"^[0-9]{8}$")
EXPECTED_COHORTS = (
    ("cohort-01-mvp20", 20),
    ("cohort-02-next60", 60),
    ("cohort-03-next150", 150),
    ("cohort-04-remaining69", 69),
)
EXPECTED_COHORT_COUNTS = dict(EXPECTED_COHORTS)
FIRST5_AUDIT_KEYS = {
    "schema", "batch_id", "trade_date", "status", "error_code", "exit_code", "completed_at",
    "monitoring_only", "formal_valuation", "route_count", "receipt_count", "evidence_digest",
}
PREDECESSOR_COHORTS = {
    "cohort-01-mvp20": None,
    "cohort-02-next60": "cohort-01-mvp20",
    "cohort-03-next150": "cohort-02-next60",
    "cohort-04-remaining69": "cohort-03-next150",
}


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _exact_keys(value: object, expected: set[str]) -> bool:
    return isinstance(value, Mapping) and set(value) == expected


def load_plan() -> tuple[dict[str, list[str]] | None, str]:
    """Load and verify every cohort before allowing an execution attempt."""
    try:
        body = json.loads(PLAN.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None, "rollout_plan_unavailable"
    expected = {
        "schema_version", "authorization_id", "scope_record_sha256", "route_manifest_sha256", "execution_mode",
        "monitoring_only", "formal_valuation_enabled", "export_enabled", "commercial_service_enabled",
        "hard_rejected_identities", "cohort_release_gates", "cohorts",
    }
    if (
        not _exact_keys(body, expected)
        or body.get("schema_version") != "data-p0-monitoring-300-rollout-v1"
        or body.get("execution_mode") != "audit_gated_automatic_staged_cohort_only"
        or body.get("monitoring_only") is not True
        or body.get("formal_valuation_enabled") is not False
        or body.get("export_enabled") is not False
        or body.get("commercial_service_enabled") is not False
        or body.get("scope_record_sha256") != _sha256(SCOPE)
        or body.get("route_manifest_sha256") != _sha256(ROUTES)
        or not isinstance(body.get("cohorts"), list)
        or len(body["cohorts"]) != len(EXPECTED_COHORTS)
    ):
        return None, "rollout_plan_invalid"
    routes, route_error = load_monitoring_routes()
    if route_error:
        return None, route_error
    expected_codes = set(routes)
    cohorts: dict[str, list[str]] = {}
    seen: set[str] = set()
    seen_providers: set[str] = set()
    for item, (cohort_id, expected_count) in zip(body["cohorts"], EXPECTED_COHORTS, strict=True):
        if not _exact_keys(item, {"cohort_id", "route_count", "canonical_codes"}) or item.get("cohort_id") != cohort_id:
            return None, "rollout_plan_invalid"
        codes = item.get("canonical_codes")
        if not isinstance(codes, list) or item.get("route_count") != expected_count or len(codes) != expected_count:
            return None, "rollout_plan_invalid"
        normalized = [str(value) for value in codes]
        if len(set(normalized)) != len(normalized) or any(code not in expected_codes or "930903" in code for code in normalized):
            return None, "rollout_plan_identity_invalid"
        # A signed canonical list is insufficient if two identities collapse
        # onto one provider route or a non-PR/different contract slips into the
        # cohort. Reject this before any provider or database activity.
        providers = []
        for code in normalized:
            route = routes.get(code)
            if (
                not isinstance(route, Mapping)
                or route.get('variant') != 'PR'
                or route.get('source_contract_id') != 'tushare-index-daily-monitoring-v1'
                or not isinstance(route.get('provider_code'), str)
                or not route['provider_code'].strip()
            ):
                return None, 'rollout_plan_provider_route_invalid'
            providers.append(route['provider_code'])
        if len(set(providers)) != len(providers) or seen_providers.intersection(providers):
            return None, 'rollout_plan_provider_route_duplicate'
        seen_providers.update(providers)
        seen.update(normalized)
        cohorts[cohort_id] = normalized
    return (cohorts, "") if seen == expected_codes and len(seen) == 299 else (None, "rollout_plan_incomplete")


def latest_first5_pass() -> tuple[bool, str]:
    """Require an actual first-five audit record before broader monitoring writes.

    The durable envelope is an operator hand-off, not the authority by itself.
    Before a broader cohort can begin, its referenced SQLite batch is re-read
    through the same read-only first-five auditor.  This rejects a stale,
    copied, or syntactically plausible audit file if the underlying receipt,
    identity, licence, append-only, or valuation-disabled facts no longer
    validate.  The revalidation performs no provider request and no database
    write.
    """
    try:
        candidates = sorted(AUDIT_DIRECTORY.glob("first5-monitoring-audit-*.json"), reverse=True)
        for candidate in candidates:
            body = json.loads(candidate.read_text(encoding="utf-8"))
            if not _exact_keys(body, FIRST5_AUDIT_KEYS):
                continue
            if (
                body.get("schema") == "guanlan-first5-monitoring-audit-v1"
                and isinstance(body.get("batch_id"), str)
                and body["batch_id"].strip()
                and isinstance(body.get("trade_date"), str)
                and DATE.fullmatch(body["trade_date"])
                and body.get("status") == "pass"
                and body.get("exit_code") == 0
                and body.get("monitoring_only") is True
                and body.get("formal_valuation") == "disabled"
                and body.get("route_count") == 5
                and body.get("receipt_count") == 5
                and isinstance(body.get("evidence_digest"), str)
                and re.fullmatch(r"[0-9a-f]{64}", body["evidence_digest"])
            ):
                current_passed, current_trade_date = revalidate_first5_batch(
                    str(body["batch_id"]), expected_evidence_digest=body["evidence_digest"])
                if current_passed and current_trade_date == body["trade_date"]:
                    return True, current_trade_date
                return False, current_trade_date
    except OSError:
        # An inaccessible audit store is operationally different from an
        # empty store.  Keep the monitoring gate closed, but expose a stable,
        # non-sensitive diagnostic so a scheduled run is not misreported as
        # "no audit has ever existed".
        return False, "first5_e2e_audit_unavailable"
    except (UnicodeDecodeError, json.JSONDecodeError):
        pass
    return False, "first5_e2e_audit_missing_or_not_passed"


def revalidate_first5_batch(batch_id: str, *, expected_evidence_digest: str | None = None) -> tuple[bool, str]:
    """Read the referenced batch again without writing an audit envelope."""
    try:
        result = audit_first5_monitoring_batch.audit(batch_id, historical_replay=True)
    except Exception:
        return False, "first5_e2e_audit_current_validation_failed"
    trade_date = result.get("trade_date")
    if (
        result.get("status") == "pass"
        and result.get("exit_code") == 0
        and result.get("monitoring_only") is True
        and result.get("formal_valuation") == "disabled"
        and result.get("route_count") == 5
        and result.get("receipt_count") == 5
        and isinstance(trade_date, str)
        and DATE.fullmatch(trade_date)
        and isinstance(expected_evidence_digest, str)
        and re.fullmatch(r"[0-9a-f]{64}", expected_evidence_digest)
        and result.get('evidence_digest') == expected_evidence_digest
    ):
        return True, trade_date
    return False, "first5_e2e_audit_current_validation_failed"


def cohort_audit_pass(cohort_id: str, *, admitted_before: datetime | None = None) -> tuple[bool, str]:
    """Return a pass only for this cohort's fixed-shape completion audit."""
    if admitted_before is not None and (
        not isinstance(admitted_before, datetime) or admitted_before.utcoffset() is None
    ):
        return False, "admission_cutoff_invalid"
    if cohort_id not in EXPECTED_COHORT_COUNTS:
        return False, "cohort_not_authorized"
    try:
        candidates = sorted(AUDIT_DIRECTORY.glob(f"cohort-monitoring-audit-{cohort_id}-*.json"), reverse=True)
        for candidate in candidates:
            body = json.loads(candidate.read_text(encoding="utf-8"))
            # Revalidating an old scheduled batch must use the scope admitted
            # before it started, never today's larger scope. Skip newer records
            # individually so they cannot hide an older eligible admission.
            if admitted_before is not None and cohort_id == 'cohort-01-mvp20':
                try:
                    completed = datetime.fromisoformat(body['completed_at'].replace('Z', '+00:00'))
                    if completed.utcoffset() is None or completed >= admitted_before:
                        continue
                except (KeyError, TypeError, ValueError, AttributeError):
                    continue
            if cohort_id != 'cohort-01-mvp20':
                # Later stages require a real desktop value audit. Legacy
                # metadata-only v2/v3/v5 passes are not release evidence.
                if isinstance(body, dict) and body.get('schema') == 'guanlan-monitoring-cohort-audit-v6':
                    from tools.cohort_projection import read_pass
                    try:
                        verified = read_pass(candidate, admitted_before=admitted_before)
                        if verified['cohort_id'] == cohort_id:
                            return True, verified['trade_date']
                    except (ValueError, OSError, sqlite3.Error):
                        continue
                continue
            if isinstance(body, dict) and body.get("schema") == "guanlan-monitoring-cohort-audit-v4":
                from tools.retry_cohort_receipt import read_pass_receipt

                try:
                    verified = read_pass_receipt(candidate)
                    if verified['cohort_id'] == cohort_id:
                        return True, verified['trade_date']
                except (ValueError, OSError):
                    continue
                continue
            if isinstance(body, dict) and body.get("schema") == "guanlan-monitoring-cohort-audit-v5":
                v5_keys = {
                    "schema", "cohort_id", "batch_ids", "trade_date", "status", "error_code", "exit_code",
                    "completed_at", "monitoring_only", "formal_valuation", "route_count", "receipt_count",
                    "evidence_digest",
                }
                batch_ids = body.get("batch_ids")
                if (
                    _exact_keys(body, v5_keys)
                    and body.get("cohort_id") == cohort_id
                    and body.get("status") == "pass"
                    and body.get("exit_code") == 0
                    and body.get("monitoring_only") is True
                    and body.get("formal_valuation") == "disabled"
                    and body.get("route_count") == EXPECTED_COHORT_COUNTS[cohort_id]
                    and body.get("receipt_count") == EXPECTED_COHORT_COUNTS[cohort_id]
                    and isinstance(batch_ids, list) and 1 <= len(batch_ids) <= 64
                    and len(set(batch_ids)) == len(batch_ids)
                    and all(isinstance(batch_id, str) and batch_id.strip() for batch_id in batch_ids)
                ):
                    from tools.audit_monitoring_rollout_cohort import audit_retry_chain_cohort

                    current = audit_retry_chain_cohort(cohort_id, batch_ids)
                    if (
                        current.get("status") == "pass"
                        and current.get("trade_date") == body.get("trade_date")
                        and current.get("evidence_digest") == body.get("evidence_digest")
                    ):
                        return True, str(body["trade_date"])
                continue
            v2_keys = {
                "schema", "cohort_id", "batch_id", "trade_date", "status", "error_code", "exit_code", "completed_at",
                "monitoring_only", "formal_valuation", "route_count", "receipt_count", "evidence_digest",
            }
            v3_keys = {
                "schema", "cohort_id", "batch_ids", "trade_date", "status", "error_code", "exit_code", "completed_at",
                "monitoring_only", "formal_valuation", "route_count", "receipt_count", "evidence_digest",
            }
            is_v2 = _exact_keys(body, v2_keys) and body.get("schema") == "guanlan-monitoring-cohort-audit-v2"
            is_v3 = _exact_keys(body, v3_keys) and body.get("schema") == "guanlan-monitoring-cohort-audit-v3"
            if not is_v2 and not is_v3:
                continue
            if is_v3:
                batch_ids = body.get("batch_ids")
                if (
                    not isinstance(batch_ids, list) or len(batch_ids) != 2
                    or len(set(batch_ids)) != 2
                    or not all(isinstance(batch_id, str) and batch_id.strip() for batch_id in batch_ids)
                ):
                    continue
            if (
                body.get("cohort_id") == cohort_id
                and (is_v3 or (isinstance(body.get("batch_id"), str) and body["batch_id"].strip()))
                and isinstance(body.get("trade_date"), str)
                and DATE.fullmatch(body["trade_date"])
                and body.get("status") == "pass"
                and body.get("exit_code") == 0
                and body.get("monitoring_only") is True
                and body.get("formal_valuation") == "disabled"
                and body.get("route_count") == EXPECTED_COHORT_COUNTS[cohort_id]
                and body.get("receipt_count") == EXPECTED_COHORT_COUNTS[cohort_id]
                and isinstance(body.get("evidence_digest"), str)
                and re.fullmatch(r"[0-9a-f]{64}", body["evidence_digest"])
            ):
                return True, body["trade_date"]
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        pass
    return False, f"cohort_audit_missing_or_not_passed:{cohort_id}"


def latest_cohort_pass(cohort_id: str) -> tuple[bool, str]:
    """Require the immediate predecessor's independently recorded audit.

    A passed first-five audit only permits the *first* 20-index cohort.  Every
    later stage needs its own predecessor audit; this prevents an operator
    from using the original first-five evidence as a blanket approval for all
    299 monitoring routes.
    """
    if cohort_id not in PREDECESSOR_COHORTS:
        return False, "cohort_not_authorized"
    predecessor = PREDECESSOR_COHORTS[cohort_id]
    if predecessor is None:
        return latest_first5_pass()
    passed, trade_date = cohort_audit_pass(predecessor)
    return (True, trade_date) if passed else (False, f"previous_cohort_audit_missing_or_not_passed:{predecessor}")


def verify(cohort_id: str) -> dict[str, object]:
    verdict = verify_monitoring_300_scope()
    if verdict.license_status != "tushare_entitled":
        return {"status": "restricted", "error_code": verdict.reason or "license_unverified"}
    cohorts, error = load_plan()
    if cohorts is None:
        return {"status": "restricted", "error_code": error}
    if cohort_id not in cohorts:
        return {"status": "restricted", "error_code": "cohort_not_authorized"}
    passed, audit = latest_cohort_pass(cohort_id)
    if not passed:
        return {
            "status": "blocked",
            "error_code": str(audit),
            "cohort_id": cohort_id,
            "route_count": len(cohorts[cohort_id]),
            "formal_valuation": "disabled",
        }
    return {
        "status": "ready",
        "cohort_id": cohort_id,
        "route_count": len(cohorts[cohort_id]),
        "predecessor_audit_trade_date": audit,
        "predecessor_cohort_id": PREDECESSOR_COHORTS[cohort_id] or "first5",
        "formal_valuation": "disabled",
    }


def execution_time_gate(trade_date: str, now: datetime | None = None) -> tuple[bool, str]:
    """Allow a bootstrap write only for today's completed China market session.

    The read-only ``verify`` command remains usable at any time.  This extra
    boundary prevents a direct ``--execute`` invocation from creating a whole
    delayed cohort before the provider has published the current close.
    """
    instant = now or datetime.now(timezone.utc)
    if instant.tzinfo is None or instant.utcoffset() is None:
        return False, "execution_clock_timezone_required"
    # Lazy import avoids the scheduler -> schedule resolver -> rollout module
    # cycle when this file is executed as the direct command-line entrypoint.
    from tools.run_authorized_after_close_monitoring import CHINA_STANDARD_TIME, after_close_window

    local_trade_date = instant.astimezone(CHINA_STANDARD_TIME).strftime("%Y%m%d")
    if trade_date != local_trade_date:
        return False, "target_trade_date_not_current_local_date"
    return after_close_window(instant)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run exactly one approved Guanlan monitoring cohort.")
    parser.add_argument("--cohort", choices=[item[0] for item in EXPECTED_COHORTS], required=True)
    parser.add_argument("--trade-date", help="YYYYMMDD; required only with --execute")
    parser.add_argument("--execute", action="store_true", help="perform one monitoring-only write attempt")
    parser.add_argument("--acknowledge-monitoring-only", action="store_true")
    args = parser.parse_args(argv)
    result = verify(args.cohort)
    if not args.execute:
        print(json.dumps(result, ensure_ascii=False, sort_keys=True))
        return 0 if result["status"] == "ready" else 2
    if not args.acknowledge_monitoring_only or not args.trade_date or not DATE.fullmatch(args.trade_date):
        parser.error("--execute requires --trade-date YYYYMMDD and --acknowledge-monitoring-only")
    in_window, window_error = execution_time_gate(args.trade_date)
    if not in_window:
        print(json.dumps({
            "status": "restricted",
            "error_code": window_error,
            "cohort_id": args.cohort,
            "monitoring_only": True,
            "formal_valuation": "disabled",
        }, ensure_ascii=False, sort_keys=True))
        return 2
    if result["status"] != "ready":
        print(json.dumps(result, ensure_ascii=False, sort_keys=True))
        return 2
    cohorts, _ = load_plan()
    assert cohorts is not None
    # The worker independently re-checks the per-route license, identity, price
    # receipt, dates, units, and append-only database invariants.
    outcome = DailyUpdateWorker().run_once(
        args.trade_date,
        codes=cohorts[args.cohort],
        mode=f"monitoring-{args.cohort}",
        retry_delay_minutes=5,
    )
    outcome["cohort_id"] = args.cohort
    outcome["formal_valuation"] = "disabled"
    print(json.dumps(outcome, ensure_ascii=False, sort_keys=True))
    return 0 if outcome.get("status") in {"success", "partial", "delayed", "restricted", "blocked", "locked"} else 1


if __name__ == "__main__":
    raise SystemExit(main())
