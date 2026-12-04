"""Read-only proof that a headless receipt, SQLite batch and desktop agree."""
from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path
import re
import sqlite3
import sys
from datetime import datetime, timezone
from typing import Callable


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.audit_first5_monitoring_e2e import audit_first5_monitoring
from tools.scheduled_run_receipt import DEFAULT_ROOT


TASK = "after-close-research"
NAME = re.compile(r"^after-close-research-[0-9]{8}T[0-9]{12}Z-([0-9A-F]{16})\.json$")
EXPECTED_METRICS = frozenset({"PE", "PE_TTM", "PB"})
CANDIDATE_NAME = re.compile(
    r"^scheduled-current-valuation-candidate-000300CSI-([0-9]{8})-([0-9a-f]{16})\.json$"
)
CANDIDATE_METRICS = frozenset({
    "pe_ttm", "pb", "ps_ttm", "dividend_yield_ttm",
    "roe_ttm_derived", "earnings_yield_ttm",
})
CANDIDATE_CONTRACT = {
    "pe_ttm": ("x", "accepted_index_dailybasic"),
    "pb": ("x", "accepted_index_dailybasic"),
    "ps_ttm": ("x", "candidate_reference_missing"),
    "dividend_yield_ttm": ("percent", "candidate_reference_missing"),
    "roe_ttm_derived": ("percent", "derived_from_accepted_pe_pb"),
    "earnings_yield_ttm": ("percent", "derived_from_accepted_pe"),
}


def _prospective_availability_valid(body: dict[str, object], trade_date: str) -> bool:
    if body.get("schema") != "guanlan.scheduled-current-valuation-candidate.v2":
        return False
    evidence = body.get("availabilityEvidence")
    if not isinstance(evidence, dict) or set(evidence) != {
            "tradeDate", "dailyBasicCollectedAt", "weightCollectedAt",
            "candidateCalculatedAt", "prospectiveCollection"}:
        return False
    if evidence.get("tradeDate") != trade_date or evidence.get("prospectiveCollection") is not True:
        return False
    parsed: dict[str, datetime] = {}
    try:
        for key in ("dailyBasicCollectedAt", "weightCollectedAt", "candidateCalculatedAt"):
            value = evidence.get(key)
            if not isinstance(value, str):
                return False
            instant = datetime.fromisoformat(value.replace("Z", "+00:00"))
            if instant.tzinfo is None or instant.utcoffset() != timezone.utc.utcoffset(instant):
                return False
            parsed[key] = instant
    except ValueError:
        return False
    if parsed["dailyBasicCollectedAt"].strftime("%Y%m%d") != trade_date:
        return False
    calculated = parsed["candidateCalculatedAt"]
    return parsed["dailyBasicCollectedAt"] <= calculated and parsed["weightCollectedAt"] <= calculated


def _source_artifacts_valid(project_root: Path, body: dict[str, object]) -> bool:
    artifacts = body.get("sourceArtifacts")
    hashes = body.get("sourceHashes")
    evidence = body.get("availabilityEvidence")
    if (not isinstance(artifacts, dict) or set(artifacts) != {"dailyBasic", "weights"}
            or not isinstance(hashes, dict) or not isinstance(evidence, dict)):
        return False
    expected_times = {"dailyBasic": evidence.get("dailyBasicCollectedAt"),
                      "weights": evidence.get("weightCollectedAt")}
    root = project_root / "data" / "research_candidate_inbox"
    for key in ("dailyBasic", "weights"):
        item = artifacts.get(key)
        if not isinstance(item, dict) or set(item) != {"file", "sha256", "fetchedAt"}:
            return False
        name, digest = item.get("file"), item.get("sha256")
        if (not isinstance(name, str) or Path(name).name != name or not name.endswith(".json")
                or not isinstance(digest, str) or not re.fullmatch(r"[0-9A-F]{64}", digest)
                or hashes.get(key) != digest or item.get("fetchedAt") != expected_times[key]):
            return False
        try:
            raw = (root / name).read_bytes()
        except OSError:
            return False
        if not raw or hashlib.sha256(raw).hexdigest().upper() != digest:
            return False
    return True


def _latest_receipt(root: Path) -> tuple[dict[str, object] | None, str]:
    candidates = sorted(root.glob(f"{TASK}-*.json"), reverse=True) if root.is_dir() else []
    if not candidates:
        return None, "scheduled_receipt_missing"
    path = candidates[0]
    match = NAME.fullmatch(path.name)
    if match is None:
        return None, "scheduled_receipt_name_invalid"
    try:
        raw = path.read_bytes()
        if len(raw) <= 0 or len(raw) > 64 * 1024:
            return None, "scheduled_receipt_size_invalid"
        if hashlib.sha256(raw).hexdigest().upper()[:16] != match.group(1):
            return None, "scheduled_receipt_hash_invalid"
        body = json.loads(raw)
    except (OSError, UnicodeError, json.JSONDecodeError):
        return None, "scheduled_receipt_unreadable"
    if (not isinstance(body, dict) or set(body) != {"schema", "task", "recordedAt", "result"}
            or body.get("schema") != "guanlan.scheduled-run-receipt.v1"
            or body.get("task") != TASK or not isinstance(body.get("recordedAt"), str)
            or not isinstance(body.get("result"), dict)):
        return None, "scheduled_receipt_schema_invalid"
    body["_file"] = path.name
    return body, ""


def _target(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    normalized = value.replace("-", "")
    return normalized if len(normalized) == 8 and normalized.isdigit() else None


def _verify_candidate(project_root: Path, result: dict[str, object], trade_date: str) -> str:
    candidate = result.get("current_valuation_candidate")
    if not isinstance(candidate, dict) or candidate.get("status") != "candidate_refreshed":
        return "scheduled_candidate_not_refreshed"
    if (_target(candidate.get("trade_date")) != trade_date
            or candidate.get("formal_valuation") != "disabled"
            or candidate.get("desktop_publish") is not False):
        return "scheduled_candidate_receipt_invalid"
    artifact = candidate.get("artifact")
    if not isinstance(artifact, str):
        return "scheduled_candidate_artifact_invalid"
    match = CANDIDATE_NAME.fullmatch(artifact)
    if match is None or match.group(1) != trade_date:
        return "scheduled_candidate_artifact_invalid"
    path = project_root / "data" / "research_candidate_inbox" / artifact
    try:
        raw = path.read_bytes()
        if not raw or len(raw) > 256 * 1024 or hashlib.sha256(raw).hexdigest()[:16] != match.group(2):
            return "scheduled_candidate_artifact_hash_invalid"
        body = json.loads(raw)
    except (OSError, UnicodeError, json.JSONDecodeError):
        return "scheduled_candidate_artifact_unreadable"
    if (not isinstance(body, dict)
            or body.get("schema") not in {"guanlan.scheduled-current-valuation-candidate.v1",
                                          "guanlan.scheduled-current-valuation-candidate.v2"}
            or body.get("indexCode") != "000300.CSI"
            or _target(body.get("tradeDate")) != trade_date
            or body.get("formalValuation") != "disabled"
            or body.get("databaseWrite") is not False
            or body.get("desktopPublish") is not False):
        return "scheduled_candidate_artifact_contract_invalid"
    if body.get("schema") == "guanlan.scheduled-current-valuation-candidate.v2" \
            and not _prospective_availability_valid(body, trade_date):
        return "scheduled_candidate_availability_invalid"
    if body.get("schema") == "guanlan.scheduled-current-valuation-candidate.v2" \
            and not _source_artifacts_valid(project_root, body):
        return "scheduled_candidate_source_artifact_invalid"
    metrics = body.get("metrics")
    if not isinstance(metrics, dict) or set(metrics) != CANDIDATE_METRICS:
        return "scheduled_candidate_metric_set_incomplete"
    for key, item in metrics.items():
        unit, state = CANDIDATE_CONTRACT[key]
        if (not isinstance(item, dict) or isinstance(item.get("value"), bool)
                or not isinstance(item.get("value"), (int, float))
                or not math.isfinite(float(item["value"])) or float(item["value"]) <= 0):
            return "scheduled_candidate_metric_invalid"
        if item.get("unit") != unit or item.get("state") != state:
            return "scheduled_candidate_metric_contract_invalid"
        if key in {"ps_ttm", "dividend_yield_ttm"}:
            coverage = item.get("marketValueCoveragePercent")
            if (isinstance(coverage, bool) or not isinstance(coverage, (int, float))
                    or not math.isfinite(float(coverage)) or not 0 < float(coverage) <= 100):
                return "scheduled_candidate_coverage_invalid"
    return ""


def verify(project_root: Path = ROOT, receipt_root: Path = DEFAULT_ROOT,
           desktop_audit: Callable[[Path, str], dict[str, object]] = audit_first5_monitoring) -> dict[str, object]:
    body, error = _latest_receipt(receipt_root)
    if error or body is None:
        return {"status": "pending", "error_code": error, "formal_valuation": "disabled"}
    result = body["result"]
    assert isinstance(result, dict)
    if result.get("status") != "success":
        return {"status": "failed", "error_code": result.get("error_code") or "scheduled_run_not_success",
                "receipt": body["_file"], "formal_valuation": "disabled"}
    batch_id = result.get("batch_id")
    trade_date = _target(result.get("target_trade_date"))
    completed = result.get("basic_metrics_completed_codes")
    if (not isinstance(batch_id, str) or not batch_id or trade_date is None
            or not isinstance(completed, list) or len(completed) != 2
            or set(completed) != {"000300.CSI", "000905.CSI"}):
        return {"status": "failed", "error_code": "scheduled_receipt_scope_invalid",
                "receipt": body["_file"], "formal_valuation": "disabled"}
    database = project_root / "data" / "guanlan_mvp.db"
    try:
        connection = sqlite3.connect(f"file:{database.resolve().as_posix()}?mode=ro", uri=True)
        connection.row_factory = sqlite3.Row
        try:
            connection.execute("PRAGMA query_only=ON")
            connection.execute("BEGIN")
            batch = connection.execute(
                "SELECT batch_id,status,success_count,fail_count FROM daily_update_batches "
                "WHERE target_trade_date=? AND mode='scheduled' ORDER BY started_at DESC LIMIT 1",
                (trade_date,),
            ).fetchone()
            if (batch is None or batch["batch_id"] != batch_id or batch["status"] != "success"
                    or batch["fail_count"] != 0 or batch["success_count"] != result.get("success_count")):
                raise ValueError("scheduled_receipt_batch_mismatch")
            placeholders = ",".join("?" for _ in completed)
            rows = connection.execute(
                f"""SELECT m.code,m.metric,m.value,m.unit,m.quality_status,m.canonical_code,
                           m.provider_code,m.variant,m.license_status,m.batch_id,
                           m.receipt_digest,m.target_trade_date,m.actual_data_date,
                           b.status AS metric_batch_status,b.success_count AS metric_batch_success,
                           b.fail_count AS metric_batch_fail,i.status AS metric_item_status,
                           i.receipt_digest AS metric_item_digest,r.status AS receipt_status
                    FROM index_metrics_daily m
                    JOIN metrics_update_batches b ON b.batch_id=m.batch_id
                    JOIN metrics_update_items i ON i.batch_id=m.batch_id AND i.code=m.code
                         AND i.target_trade_date=m.trade_date
                    JOIN source_receipt r ON r.batch_id=m.batch_id
                         AND r.response_digest=m.receipt_digest
                         AND r.canonical_code=m.code AND r.provider_code=m.provider_code
                         AND r.variant=m.variant AND r.license_status=m.license_status
                         AND r.target_trade_date=m.trade_date AND r.actual_data_date=m.trade_date
                    WHERE m.trade_date=? AND m.code IN ({placeholders})
                    ORDER BY m.code,m.metric""",
                (trade_date, *completed),
            ).fetchall()
        finally:
            connection.close()
    except sqlite3.Error:
        return {"status": "failed", "error_code": "scheduled_receipt_database_unavailable",
                "receipt": body["_file"], "formal_valuation": "disabled"}
    grouped: dict[str, set[str]] = {code: set() for code in completed}
    bindings: dict[str, tuple[str, str]] = {}
    try:
        for row in rows:
            code = str(row["code"])
            if (code not in grouped or row["metric"] not in EXPECTED_METRICS
                    or not isinstance(row["value"], (int, float)) or float(row["value"]) <= 0
                    or row["unit"] != "ratio_x" or row["quality_status"] != "accepted"
                    or row["canonical_code"] != code or not row["provider_code"]
                    or row["variant"] != "PR" or not row["license_status"]
                    or not row["batch_id"] or not row["receipt_digest"]
                    or row["target_trade_date"] != trade_date or row["actual_data_date"] != trade_date
                    or row["metric_batch_status"] != "success"
                    or row["metric_batch_success"] != 1 or row["metric_batch_fail"] != 0
                    or row["metric_item_status"] != "updated"
                    or row["metric_item_digest"] != row["receipt_digest"]
                    or row["receipt_status"] != "accepted"
                    or row["metric"] in grouped[code]):
                raise ValueError("scheduled_metric_contract_mismatch")
            binding = (str(row["batch_id"]), str(row["receipt_digest"]))
            if code in bindings and bindings[code] != binding:
                raise ValueError("scheduled_metric_contract_mismatch")
            bindings[code] = binding
            grouped[code].add(str(row["metric"]))
        if any(metrics != EXPECTED_METRICS for metrics in grouped.values()):
            raise ValueError("scheduled_metric_set_incomplete")
        desktop = desktop_audit(project_root, trade_date)
        if (not isinstance(desktop, dict) or desktop.get("status") != "pass"
                or desktop.get("trade_date") != trade_date
                or desktop.get("desktop_status_envelope") != "verified"
                or desktop.get("desktop_market_envelope") != "verified"):
            raise ValueError("scheduled_desktop_audit_failed")
        candidate_error = _verify_candidate(project_root, result, trade_date)
        if candidate_error:
            raise ValueError(candidate_error)
        # The latest artifact is not sufficient evidence by itself: every
        # exchange-open day between the first and latest candidate must remain
        # present and bound to accepted same-day basic metrics.
        from tools.verify_candidate_daily_history import verify as verify_candidate_history
        candidate_history = verify_candidate_history(
            project_root,
            project_root / "data" / "research_candidate_inbox",
            database,
        )
        if candidate_history.get("status") != "pass":
            raise ValueError(str(candidate_history.get("error_code") or "candidate_history_failed"))
    except (ValueError, TypeError) as exception:
        return {"status": "failed", "error_code": str(exception),
                "receipt": body["_file"], "formal_valuation": "disabled"}
    return {
        "status": "pass", "trade_date": trade_date, "batch_id": batch_id,
        "price_rows": int(batch["success_count"]), "metric_indices": len(grouped),
        "metric_fields_per_index": len(EXPECTED_METRICS), "desktop_projection": "verified",
        "candidate_metrics": len(CANDIDATE_METRICS), "candidate_artifact": "verified",
        "candidate_days": int(candidate_history["candidate_days"]),
        "receipt": body["_file"], "formal_valuation": "disabled",
    }


def main() -> int:
    result = verify()
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    return 0 if result["status"] == "pass" else 1


if __name__ == "__main__":
    raise SystemExit(main())
