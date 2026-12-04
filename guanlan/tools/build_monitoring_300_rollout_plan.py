"""Build the local, monitoring-only rollout plan for the authorized 300-index directory.

This is deliberately a *planning* artifact: it never reads credentials, opens a
network connection, or writes market data.  A later controlled runner must
consume one completed cohort at a time after its predecessor has passed its
receipt and data-quality gates.
"""
from __future__ import annotations

import hashlib
import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from monitoring_scope_evidence import load_monitoring_routes, verify_monitoring_300_scope


MVP20 = ROOT / "data" / "mvp20_monitoring_candidates.v1.json"
OUTPUT = ROOT / "data" / "monitoring_300_rollout_plan.v1.json"


def _canonical_json(value: object) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def _sha256(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _atomic_write(path: Path, value: bytes) -> None:
    descriptor, temporary = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(value)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def _mvp20_codes(allowed: set[str]) -> list[str]:
    raw = json.loads(MVP20.read_text(encoding="utf-8"))
    candidates = raw.get("candidates")
    if not isinstance(candidates, list) or len(candidates) != 20:
        raise ValueError("mvp20_candidate_contract_invalid")
    codes = [str(item.get("code", "")).upper() for item in candidates if isinstance(item, dict)]
    if len(codes) != 20 or len(set(codes)) != 20 or any(code not in allowed for code in codes):
        raise ValueError("mvp20_candidate_identity_contract_invalid")
    return codes


def build() -> dict[str, object]:
    scope = verify_monitoring_300_scope()
    if scope.license_status != "tushare_entitled":
        raise ValueError(f"monitoring_scope_not_entitled:{scope.reason}")
    routes, route_error = load_monitoring_routes()
    if route_error:
        raise ValueError(route_error)
    allowed_codes = sorted(routes)
    allowed = set(allowed_codes)
    first20 = _mvp20_codes(allowed)
    remaining = [code for code in allowed_codes if code not in set(first20)]
    cohorts = [
        ("cohort-01-mvp20", 20, first20),
        ("cohort-02-next60", 60, remaining[:60]),
        ("cohort-03-next150", 150, remaining[60:210]),
        ("cohort-04-remaining69", 69, remaining[210:]),
    ]
    if sum(expected for _, expected, _ in cohorts) != 299 or any(len(codes) != expected for _, expected, codes in cohorts):
        raise ValueError("rollout_cohort_count_contract_invalid")
    flat = [code for _, _, codes in cohorts for code in codes]
    if len(flat) != 299 or len(set(flat)) != 299 or set(flat) != allowed or any("930903" in code for code in flat):
        raise ValueError("rollout_identity_contract_invalid")
    plan = {
        "schema_version": "data-p0-monitoring-300-rollout-v1",
        "authorization_id": "user-authorized-personal-local-monitoring-300-20260816",
        "scope_record_sha256": _sha256((ROOT / "data" / "tushare_monitoring_300_scope.v1.json").read_bytes()),
        "route_manifest_sha256": _sha256((ROOT / "data" / "monitoring_300_index_routes.v1.json").read_bytes()),
        # The user authorises local, personal after-close monitoring only.  A
        # separate dispatcher still starts exactly one *pending* cohort, after
        # its predecessor audit has passed; this value never authorises metric,
        # valuation, export, or commercial execution.
        "execution_mode": "audit_gated_automatic_staged_cohort_only",
        "monitoring_only": True,
        "formal_valuation_enabled": False,
        "export_enabled": False,
        "commercial_service_enabled": False,
        "hard_rejected_identities": ["930903.CSI", "930903.SH", "930903.SZ", "930903.CN", "CSI930903"],
        "cohort_release_gates": [
            "previous_cohort_receipt_and_identity_audit_passed",
            "no_unresolved_route_or_license_exception",
            "no_metric_or_valuation_daily_write",
            "no_duplicate_trade_date_overwrite",
            "one_pending_cohort_per_after_close_run",
        ],
        "cohorts": [
            {"cohort_id": cohort_id, "route_count": count, "canonical_codes": codes}
            for cohort_id, count, codes in cohorts
        ],
    }
    payload = _canonical_json(plan)
    _atomic_write(OUTPUT, payload)
    return {"status": "written", "routeCount": len(flat), "cohortCount": len(cohorts), "sha256": _sha256(payload)}


if __name__ == "__main__":
    print(json.dumps(build(), ensure_ascii=False, sort_keys=True))
