"""Create a bounded, read-only completion audit for one staged monitoring cohort.

This tool never contacts a provider, reads a credential, starts an update, or writes
market, metric, or valuation data.  It verifies a completed batch in SQLite read-only
mode and writes only a small audit envelope that permits the immediate next cohort.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sqlite3
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from monitoring_scope_evidence import monitoring_route, verify_monitoring_300_scope
from tools.run_monitoring_rollout_cohort import EXPECTED_COHORTS, load_plan
from tools.resolve_authorized_monitoring_schedule import FIRST_FIVE


DATABASE = ROOT / "data" / "guanlan_mvp.db"
AUDIT_DIRECTORY = ROOT / "runtime" / "monitoring_audit"
DATE = re.compile(r"^[0-9]{8}$")
DIGEST = re.compile(r"^[0-9a-f]{64}$")
AUDIT_KEYS = {
    "schema", "cohort_id", "batch_id", "trade_date", "status", "error_code", "exit_code", "completed_at",
    "monitoring_only", "formal_valuation", "route_count", "receipt_count", "evidence_digest",
}
COMPOSITE_AUDIT_KEYS = {
    "schema", "cohort_id", "batch_ids", "trade_date", "status", "error_code", "exit_code", "completed_at",
    "monitoring_only", "formal_valuation", "route_count", "receipt_count", "evidence_digest",
}
ALLOWED_COHORTS = frozenset(name for name, _ in EXPECTED_COHORTS)


def _canonical(value: object) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def _sha256(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _read_batch(connection: sqlite3.Connection, batch_id: str) -> tuple[dict[str, Any], str]:
    batch = connection.execute(
        "SELECT target_trade_date,status,mode,success_count,fail_count FROM daily_update_batches WHERE batch_id=?",
        (batch_id,),
    ).fetchone()
    if batch is None:
        return {}, "batch_not_found"
    return {
        "batch": tuple(batch),
        "items": [tuple(row) for row in connection.execute(
            "SELECT code,target_trade_date,status,error_code,receipt_digest FROM daily_update_items WHERE batch_id=? ORDER BY code",
            (batch_id,),
        )],
        "receipts": [tuple(row) for row in connection.execute(
            "SELECT canonical_code,provider_code,variant,status,license_status,api_or_file,target_trade_date,actual_data_date,response_digest "
            "FROM source_receipt WHERE batch_id=? ORDER BY canonical_code",
            (batch_id,),
        )],
        "daily": [tuple(row) for row in connection.execute(
            "SELECT canonical_code,provider_code,variant,trade_date,quality_status,receipt_digest "
            "FROM index_daily WHERE batch_id=? ORDER BY canonical_code",
            (batch_id,),
        )],
        "valuation_count": int(connection.execute("SELECT count(*) FROM valuation_daily").fetchone()[0]),
    }, ""


def _validate(
    cohort_id: str,
    rows: Mapping[str, Any],
    expected_codes: list[str],
) -> tuple[str, str, int, list[dict[str, str]]]:
    target, status, mode, success_count, fail_count = rows["batch"]
    expected = set(expected_codes)
    if not isinstance(target, str) or not DATE.fullmatch(target):
        return "batch_target_date_invalid", "", 0, []
    if status != "success" or mode != f"monitoring-{cohort_id}" or success_count != len(expected) or fail_count != 0:
        return "batch_not_clean_success", target, 0, []
    if rows["valuation_count"] != 0:
        return "formal_valuation_not_disabled", target, 0, []
    items = {str(row[0]): row for row in rows["items"]}
    receipts = {str(row[0]): row for row in rows["receipts"]}
    daily = {str(row[0]): row for row in rows["daily"]}
    if (
        len(rows["items"]) != len(expected) or len(rows["receipts"]) != len(expected) or len(rows["daily"]) != len(expected)
        or set(items) != expected or set(receipts) != expected or set(daily) != expected
    ):
        return "cohort_route_set_mismatch", target, 0, []
    safe_rows: list[dict[str, str]] = []
    for canonical in sorted(expected):
        route, route_error = monitoring_route(canonical)
        if route_error or route is None:
            return "cohort_route_manifest_invalid", target, 0, []
        item, receipt, daily_row = items[canonical], receipts[canonical], daily[canonical]
        item_digest = str(item[4] or "").lower()
        receipt_digest = str(receipt[8] or "").lower()
        daily_digest = str(daily_row[5] or "").lower()
        if (
            item[1] != target or item[2] != "updated" or str(item[3] or "")
            or receipt[1] != str(route["provider_code"]) or receipt[2] != "PR"
            or receipt[3] != "accepted" or receipt[4] != "tushare_entitled" or receipt[5] != "index_daily"
            or receipt[6] != target or receipt[7] != target
            or daily_row[1] != str(route["provider_code"]) or daily_row[2] != "PR"
            or daily_row[3] != target or daily_row[4] != "accepted"
            or not DIGEST.fullmatch(item_digest) or item_digest != receipt_digest or item_digest != daily_digest
        ):
            return "cohort_receipt_or_identity_mismatch", target, 0, []
        safe_rows.append({"canonical_code": canonical, "receipt_digest": item_digest})
    return "", target, len(safe_rows), safe_rows


def _validate_partition(
    rows: Mapping[str, Any],
    expected_codes: list[str],
    expected_mode: str,
) -> tuple[str, str, list[dict[str, str]]]:
    """Validate one exact append-only batch partition without widening its scope."""
    target, status, mode, success_count, fail_count = rows["batch"]
    expected = set(expected_codes)
    if not isinstance(target, str) or not DATE.fullmatch(target):
        return "batch_target_date_invalid", "", []
    if status != "success" or mode != expected_mode or success_count != len(expected) or fail_count != 0:
        return "batch_not_clean_success", target, []
    if rows["valuation_count"] != 0:
        return "formal_valuation_not_disabled", target, []
    items = {str(row[0]): row for row in rows["items"]}
    receipts = {str(row[0]): row for row in rows["receipts"]}
    daily = {str(row[0]): row for row in rows["daily"]}
    if (
        len(rows["items"]) != len(expected) or len(rows["receipts"]) != len(expected) or len(rows["daily"]) != len(expected)
        or set(items) != expected or set(receipts) != expected or set(daily) != expected
    ):
        return "cohort_route_set_mismatch", target, []
    safe_rows: list[dict[str, str]] = []
    for canonical in sorted(expected):
        route, route_error = monitoring_route(canonical)
        if route_error or route is None:
            return "cohort_route_manifest_invalid", target, []
        item, receipt, daily_row = items[canonical], receipts[canonical], daily[canonical]
        item_digest = str(item[4] or "").lower()
        receipt_digest = str(receipt[8] or "").lower()
        daily_digest = str(daily_row[5] or "").lower()
        if (
            item[1] != target or item[2] != "updated" or str(item[3] or "")
            or receipt[1] != str(route["provider_code"]) or receipt[2] != "PR"
            or receipt[3] != "accepted" or receipt[4] != "tushare_entitled" or receipt[5] != "index_daily"
            or receipt[6] != target or receipt[7] != target
            or daily_row[1] != str(route["provider_code"]) or daily_row[2] != "PR"
            or daily_row[3] != target or daily_row[4] != "accepted"
            or not DIGEST.fullmatch(item_digest) or item_digest != receipt_digest or item_digest != daily_digest
        ):
            return "cohort_receipt_or_identity_mismatch", target, []
        safe_rows.append({"canonical_code": canonical, "receipt_digest": item_digest})
    return "", target, safe_rows


def audit_first_cohort_expansion(
    cohort_id: str,
    scheduled_first5_batch_id: str,
    expansion_batch_id: str,
    *,
    database: Path = DATABASE,
    now: datetime | None = None,
) -> dict[str, object]:
    """Read-only same-date audit for the non-overlapping part of MVP20.

    The ordinary after-close task owns all five established routes.  MVP20 may
    therefore append only its 16 newly introduced routes later that day.  This
    audit joins their two immutable batches only in memory and accepts neither
    a missing established batch nor any repeated/overwritten row.
    """
    checked_at = now or datetime.now(timezone.utc)
    completed_at = checked_at.replace(microsecond=0).isoformat().replace("+00:00", "Z")
    target, safe_rows, error = "", [], ""
    cohorts, plan_error = load_plan()
    if cohort_id != "cohort-01-mvp20" or cohorts is None or cohort_id not in cohorts:
        error = "cohort_composite_not_authorized"
        expected_codes: list[str] = []
    else:
        expected_codes = cohorts[cohort_id]
    if not error and verify_monitoring_300_scope(checked_at).license_status != "tushare_entitled":
        error = "license_evidence_unverified"
    established_codes = [code for code in FIRST_FIVE if code in set(expected_codes)]
    expansion_codes = [code for code in expected_codes if code not in set(established_codes)]
    if not error and (len(established_codes) != 4 or len(expansion_codes) != 16 or scheduled_first5_batch_id == expansion_batch_id):
        error = "cohort_partition_invalid"
    if not error:
        try:
            connection = sqlite3.connect(f"file:{Path(database).resolve().as_posix()}?mode=ro", uri=True)
            try:
                first5_rows, read_error = _read_batch(connection, scheduled_first5_batch_id)
                expansion_rows, expansion_read_error = _read_batch(connection, expansion_batch_id)
            finally:
                connection.close()
            error = read_error or expansion_read_error
        except sqlite3.Error:
            first5_rows, expansion_rows, error = {}, {}, "audit_database_unavailable"
    if not error:
        # Validate all five established entries, then retain only the four that
        # belong to MVP20 in the cohort evidence digest.
        error, first5_target, first5_safe_rows = _validate_partition(first5_rows, list(FIRST_FIVE), "scheduled")
        if not error:
            error, expansion_target, expansion_safe_rows = _validate_partition(
                expansion_rows, expansion_codes, f"monitoring-{cohort_id}-expansion"
            )
        if not error and first5_target != expansion_target:
            error = "cohort_partition_trade_date_mismatch"
        if not error:
            target = first5_target
            established_set = set(established_codes)
            safe_rows = [row for row in first5_safe_rows if row["canonical_code"] in established_set] + expansion_safe_rows
            if {row["canonical_code"] for row in safe_rows} != set(expected_codes):
                error = "cohort_composite_route_set_mismatch"
                safe_rows = []
    evidence = {
        "cohort_id": cohort_id,
        "batch_ids": [scheduled_first5_batch_id, expansion_batch_id],
        "target_trade_date": target,
        "receipt_rows": sorted(safe_rows, key=lambda row: row["canonical_code"]),
        "status": "pass" if not error else "fail",
        "error_code": error,
    }
    return {
        "schema": "guanlan-monitoring-cohort-audit-v3",
        "cohort_id": cohort_id,
        "batch_ids": [scheduled_first5_batch_id, expansion_batch_id],
        "trade_date": target or "00000000",
        "status": "pass" if not error else "fail",
        "error_code": error,
        "exit_code": 0 if not error else 1,
        "completed_at": completed_at,
        "monitoring_only": True,
        "formal_valuation": "disabled",
        "route_count": len(expected_codes),
        "receipt_count": len(safe_rows),
        "evidence_digest": _sha256(_canonical(evidence)),
    }


def audit_retry_chain_cohort(
    cohort_id: str,
    batch_ids: list[str],
    *,
    database: Path = DATABASE,
    now: datetime | None = None,
) -> dict[str, object]:
    """Audit one cohort completed across immutable provider retry batches."""
    from tools.monitoring_retry_chain import inspect_chain

    checked_at = now or datetime.now(timezone.utc)
    completed_at = checked_at.replace(microsecond=0).isoformat().replace("+00:00", "Z")
    cohorts, error = load_plan()
    expected_codes = cohorts.get(cohort_id, []) if cohorts else []
    result: dict[str, object] = {"status": "fail", "error_code": error or "cohort_not_authorized"}
    if cohort_id in ALLOWED_COHORTS and expected_codes:
        if verify_monitoring_300_scope(checked_at).license_status != "tushare_entitled":
            result = {"status": "fail", "error_code": "license_evidence_unverified"}
        else:
            try:
                connection = sqlite3.connect(f"file:{Path(database).resolve().as_posix()}?mode=ro", uri=True)
                try:
                    result = inspect_chain(
                        connection, batch_ids, expected_codes, f"monitoring-{cohort_id}",
                        require_complete=False,
                    )
                finally:
                    connection.close()
            except sqlite3.Error:
                result = {"status": "fail", "error_code": "audit_database_unavailable"}
    chain_status = result.get("status")
    passed = chain_status == "pass"
    if chain_status == "incomplete":
        result = dict(result, error_code="retry_chain_incomplete")
    target = str(result.get("trade_date") or "00000000")
    safe_rows = result.get("receipt_rows") if isinstance(result.get("receipt_rows"), list) else []
    evidence = {
        "cohort_id": cohort_id,
        "batch_ids": list(batch_ids),
        "target_trade_date": target,
        "receipt_rows": safe_rows,
        "status": "pass" if passed else "fail",
        "error_code": "" if passed else str(result.get("error_code") or "retry_chain_invalid"),
    }
    return {
        "schema": "guanlan-monitoring-cohort-audit-v5",
        "cohort_id": cohort_id,
        "batch_ids": list(batch_ids),
        "trade_date": target,
        "status": "pass" if passed else "fail",
        "error_code": evidence["error_code"],
        "exit_code": 0 if passed else 1,
        "completed_at": completed_at,
        "monitoring_only": True,
        "formal_valuation": "disabled",
        "route_count": len(expected_codes),
        "receipt_count": len(safe_rows),
        "evidence_digest": _sha256(_canonical(evidence)),
    }


def audit(
    cohort_id: str,
    batch_id: str,
    *,
    database: Path = DATABASE,
    now: datetime | None = None,
) -> dict[str, object]:
    checked_at = now or datetime.now(timezone.utc)
    completed_at = checked_at.replace(microsecond=0).isoformat().replace("+00:00", "Z")
    target, receipt_count, safe_rows = "", 0, []
    cohorts, error = load_plan()
    if cohort_id not in ALLOWED_COHORTS or cohorts is None or cohort_id not in cohorts:
        error = "cohort_not_authorized"
        expected_codes: list[str] = []
    else:
        expected_codes = cohorts[cohort_id]
    if not error and verify_monitoring_300_scope(checked_at).license_status != "tushare_entitled":
        error = "license_evidence_unverified"
    if not error:
        try:
            connection = sqlite3.connect(f"file:{Path(database).resolve().as_posix()}?mode=ro", uri=True)
            try:
                rows, error = _read_batch(connection, batch_id)
            finally:
                connection.close()
        except sqlite3.Error:
            rows, error = {}, "audit_database_unavailable"
    if not error:
        error, target, receipt_count, safe_rows = _validate(cohort_id, rows, expected_codes)
    evidence = {
        "cohort_id": cohort_id,
        "batch_id": batch_id,
        "target_trade_date": target,
        "receipt_rows": safe_rows,
        "status": "pass" if not error else "fail",
        "error_code": error,
    }
    return {
        "schema": "guanlan-monitoring-cohort-audit-v2",
        "cohort_id": cohort_id,
        "batch_id": batch_id,
        "trade_date": target or "00000000",
        "status": "pass" if not error else "fail",
        "error_code": error,
        "exit_code": 0 if not error else 1,
        "completed_at": completed_at,
        "monitoring_only": True,
        "formal_valuation": "disabled",
        "route_count": len(expected_codes),
        "receipt_count": receipt_count,
        "evidence_digest": _sha256(_canonical(evidence)),
    }


def _atomic_write(path: Path, body: Mapping[str, object]) -> None:
    if set(body) != AUDIT_KEYS:
        raise ValueError("audit_shape_invalid")
    payload = _canonical(body)
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def atomic_write_composite(path: Path, body: Mapping[str, object]) -> None:
    """Persist only a fixed-shape composite audit envelope."""
    if set(body) != COMPOSITE_AUDIT_KEYS:
        raise ValueError("composite_audit_shape_invalid")
    _atomic_write_unchecked(path, body)


def _atomic_write_unchecked(path: Path, body: Mapping[str, object]) -> None:
    payload = _canonical(body)
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Audit one completed Guanlan monitoring cohort without writing market data.")
    parser.add_argument("--cohort", choices=sorted(ALLOWED_COHORTS), required=True)
    parser.add_argument("--batch-id", required=True)
    args = parser.parse_args(argv)
    result = audit(args.cohort, args.batch_id)
    output = AUDIT_DIRECTORY / f"cohort-monitoring-audit-{args.cohort}-{result['trade_date']}-{args.batch_id}.json"
    _atomic_write(output, result)
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    return int(result["exit_code"])


if __name__ == "__main__":
    raise SystemExit(main())
