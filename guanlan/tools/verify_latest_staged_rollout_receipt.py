"""Read-only verification of the latest headless monitoring-cohort rollout."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re
import sqlite3
import sys
from typing import Callable


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools import run_monitoring_rollout_cohort as rollout
from tools.scheduled_run_receipt import DEFAULT_ROOT


TASK = "staged-rollout"
NAME = re.compile(r"^staged-rollout-[0-9]{8}T[0-9]{12}Z-([0-9A-F]{16})\.json$")


def _read_latest(root: Path) -> tuple[dict[str, object] | None, str]:
    files = sorted(root.glob(f"{TASK}-*.json"), reverse=True) if root.is_dir() else []
    if not files:
        return None, "staged_receipt_missing"
    path = files[0]
    match = NAME.fullmatch(path.name)
    if match is None:
        return None, "staged_receipt_name_invalid"
    try:
        raw = path.read_bytes()
        if len(raw) <= 0 or len(raw) > 64 * 1024:
            return None, "staged_receipt_size_invalid"
        if hashlib.sha256(raw).hexdigest().upper()[:16] != match.group(1):
            return None, "staged_receipt_hash_invalid"
        body = json.loads(raw)
    except (OSError, UnicodeError, json.JSONDecodeError):
        return None, "staged_receipt_unreadable"
    if (not isinstance(body, dict) or set(body) != {"schema", "task", "recordedAt", "result"}
            or body.get("schema") != "guanlan.scheduled-run-receipt.v1"
            or body.get("task") != TASK or not isinstance(body.get("result"), dict)):
        return None, "staged_receipt_schema_invalid"
    body["_file"] = path.name
    return body, ""


def _date(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    normalized = value.replace("-", "")
    return normalized if len(normalized) == 8 and normalized.isdigit() else None


def verify(project_root: Path = ROOT, receipt_root: Path = DEFAULT_ROOT,
           audit_pass: Callable[[str], tuple[bool, str]] = rollout.cohort_audit_pass) -> dict[str, object]:
    body, error = _read_latest(receipt_root)
    if error or body is None:
        return {"status": "pending", "error_code": error, "formal_valuation": "disabled"}
    result = body["result"]
    assert isinstance(result, dict)
    if result.get("status") == "complete":
        return {"status": "complete", "receipt": body["_file"], "formal_valuation": "disabled"}
    if result.get("status") != "success":
        return {"status": "failed", "error_code": result.get("error_code") or "staged_run_not_success",
                "receipt": body["_file"], "formal_valuation": "disabled"}
    cohort = result.get("cohort_id")
    selected = result.get("selected_cohort_id")
    batch_id = result.get("batch_id")
    trade_date = _date(result.get("target_trade_date"))
    expected = rollout.EXPECTED_COHORT_COUNTS.get(cohort) if isinstance(cohort, str) else None
    recovery = result.get("cohort_recovery") is True
    established = result.get("cohort_established_route_count", 0)
    expansion = result.get("cohort_expansion_route_count", expected)
    expected_rows = expansion if isinstance(expansion, int) else None
    if (not isinstance(cohort, str) or selected != cohort or not isinstance(batch_id, str) or not batch_id
            or trade_date is None or expected is None or not isinstance(established, int) or established < 0
            or expected_rows is None or expected_rows <= 0 or established + expected_rows != expected
            or result.get("success_count") != (expected if recovery else expected_rows)
            or result.get("fail_count") != 0 or result.get("cohort_audit_status") != "pass"):
        return {"status": "failed", "error_code": "staged_receipt_scope_invalid",
                "receipt": body["_file"], "formal_valuation": "disabled"}
    if recovery:
        batch_ids = result.get("cohort_batch_ids")
        recovered = result.get("cohort_recovered_route_count")
        if (not isinstance(batch_ids, list) or not 2 <= len(batch_ids) <= 64
                or len(set(batch_ids)) != len(batch_ids)
                or not all(isinstance(value, str) and value for value in batch_ids)
                or batch_id != batch_ids[-1]
                or not isinstance(recovered, int) or not 0 < recovered < expected):
            return {"status": "failed", "error_code": "staged_recovery_scope_invalid",
                    "receipt": body["_file"], "formal_valuation": "disabled"}
        passed, audited_date = audit_pass(cohort)
        if not passed or audited_date != trade_date:
            return {"status": "failed", "error_code": "staged_independent_audit_not_passed",
                    "receipt": body["_file"], "formal_valuation": "disabled"}
        return {"status": "pass", "cohort_id": cohort, "trade_date": trade_date,
                "batch_id": batch_id, "batch_ids": batch_ids, "accepted_price_rows": expected,
                "independent_audit": "verified", "recovery": True, "receipt": body["_file"],
                "formal_valuation": "disabled"}
    database = project_root / "data" / "guanlan_mvp.db"
    try:
        connection = sqlite3.connect(f"file:{database.resolve().as_posix()}?mode=ro", uri=True)
        connection.row_factory = sqlite3.Row
        try:
            connection.execute("PRAGMA query_only=ON")
            connection.execute("BEGIN")
            batch = connection.execute(
                "SELECT target_trade_date,status,mode,success_count,fail_count FROM daily_update_batches WHERE batch_id=?",
                (batch_id,),
            ).fetchone()
            required_mode = f"monitoring-{cohort}-expansion" if established else f"monitoring-{cohort}"
            if (batch is None or batch["target_trade_date"] != trade_date or batch["status"] != "success"
                    or batch["mode"] != required_mode or batch["success_count"] != expected_rows or batch["fail_count"] != 0):
                raise ValueError("staged_batch_mismatch")
            items = connection.execute(
                "SELECT code,target_trade_date,status,error_code,receipt_digest FROM daily_update_items WHERE batch_id=?",
                (batch_id,),
            ).fetchall()
            receipts = connection.execute(
                "SELECT code,canonical_code,variant,status,target_trade_date,actual_data_date,response_digest FROM source_receipt WHERE batch_id=?",
                (batch_id,),
            ).fetchall()
            prices = connection.execute(
                "SELECT code,canonical_code,variant,trade_date,quality_status,receipt_digest FROM index_daily WHERE batch_id=?",
                (batch_id,),
            ).fetchall()
        finally:
            connection.close()
    except sqlite3.Error:
        return {"status": "failed", "error_code": "staged_database_unavailable",
                "receipt": body["_file"], "formal_valuation": "disabled"}
    except ValueError as exception:
        return {"status": "failed", "error_code": str(exception),
                "receipt": body["_file"], "formal_valuation": "disabled"}
    try:
        item_map = {str(row["code"]): row for row in items}
        receipt_map = {str(row["code"]): row for row in receipts}
        price_map = {str(row["code"]): row for row in prices}
        if (len(items) != expected_rows or len(receipts) != expected_rows or len(prices) != expected_rows
                or len(item_map) != expected_rows or len(receipt_map) != expected_rows or len(price_map) != expected_rows
                or set(item_map) != set(receipt_map) or set(item_map) != set(price_map)):
            raise ValueError("staged_identity_set_mismatch")
        if any("930903" in code for code in item_map):
            raise ValueError("staged_prohibited_identity")
        for code in item_map:
            item, receipt, price = item_map[code], receipt_map[code], price_map[code]
            digest = str(item["receipt_digest"] or "")
            if (item["target_trade_date"] != trade_date or item["status"] != "updated" or item["error_code"]
                    or not digest or receipt["canonical_code"] != code or receipt["variant"] != "PR"
                    or receipt["status"] != "accepted" or receipt["target_trade_date"] != trade_date
                    or receipt["actual_data_date"] != trade_date or receipt["response_digest"] != digest
                    or price["canonical_code"] != code or price["variant"] != "PR"
                    or price["trade_date"] != trade_date or price["quality_status"] != "accepted"
                    or price["receipt_digest"] != digest):
                raise ValueError("staged_receipt_or_price_mismatch")
        passed, audited_date = audit_pass(cohort)
        if not passed or audited_date != trade_date:
            raise ValueError("staged_independent_audit_not_passed")
    except (ValueError, TypeError) as exception:
        return {"status": "failed", "error_code": str(exception),
                "receipt": body["_file"], "formal_valuation": "disabled"}
    return {"status": "pass", "cohort_id": cohort, "trade_date": trade_date,
            "batch_id": batch_id, "accepted_price_rows": expected_rows,
            "independent_audit": "verified", "receipt": body["_file"],
            "formal_valuation": "disabled"}


def main() -> int:
    result = verify()
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    return 0 if result["status"] in {"pass", "complete"} else 1


if __name__ == "__main__":
    raise SystemExit(main())
