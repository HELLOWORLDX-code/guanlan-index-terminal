"""Create a bounded, evidence-only audit for one first-five monitoring batch.

The auditor opens SQLite read-only. It never reads a credential, contacts a
provider, starts an update, or writes market, metric, or valuation data. Only
its small audit envelope is written, after the linked batch and receipts pass.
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

from license_evidence import verify_first5_tushare_license_bundle


DATABASE = ROOT / "data" / "guanlan_mvp.db"
ROUTES = ROOT / "data" / "first5_index_routes.v1.json"
BUNDLE = ROOT / "data" / "first5_tushare_license_bundle.v1.json"
AUDIT_DIRECTORY = ROOT / "runtime" / "monitoring_audit"
DATE = re.compile(r"^[0-9]{8}$")
DIGEST = re.compile(r"^[0-9a-f]{64}$")
AUDIT_KEYS = {
    "schema", "batch_id", "trade_date", "status", "error_code", "exit_code", "completed_at",
    "monitoring_only", "formal_valuation", "route_count", "receipt_count", "evidence_digest",
}
ALLOWED_MODES = frozenset({"scheduled"})  # Initial first-five authority must come from the automatic after-close path.


def _canonical(value: object) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def _sha256(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _routes() -> tuple[dict[str, dict[str, str]], str]:
    try:
        body = json.loads(ROUTES.read_text(encoding="utf-8"))
        if set(body) != {"schema_version", "purpose", "source_contracts", "routes", "hard_reject_code_variants"}:
            return {}, "first5_routes_invalid"
        raw_routes = body.get("routes")
        if not isinstance(raw_routes, list) or len(raw_routes) != 5:
            return {}, "first5_routes_invalid"
        routes: dict[str, dict[str, str]] = {}
        for row in raw_routes:
            if not isinstance(row, Mapping) or set(row) != {
                "route_id", "canonical_code", "provider_code", "variant", "source_contract_id", "formal_valuation"
            }:
                return {}, "first5_routes_invalid"
            canonical = str(row.get("canonical_code") or "")
            provider = str(row.get("provider_code") or "")
            formal = row.get("formal_valuation")
            if (
                not canonical or not provider or canonical in routes or "930903" in canonical
                or row.get("variant") != "PR" or not isinstance(formal, Mapping)
                or set(formal) != {"enabled", "reason"} or formal.get("enabled") is not False
            ):
                return {}, "first5_routes_invalid"
            routes[canonical] = {"provider_code": provider, "variant": "PR"}
        return (routes, "") if len(routes) == 5 else ({}, "first5_routes_invalid")
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return {}, "first5_routes_unavailable"


def _read_batch(connection: sqlite3.Connection, batch_id: str) -> tuple[dict[str, Any], str]:
    batch = connection.execute(
        "SELECT target_trade_date,status,mode,success_count,fail_count FROM daily_update_batches WHERE batch_id=?",
        (batch_id,),
    ).fetchone()
    if batch is None:
        return {}, "batch_not_found"
    return {
        "batch_id": batch_id,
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
        "runs": [tuple(row) for row in connection.execute(
            "SELECT batch_id,target_trade_date,status,success_count,fail_count,retry_count,error_code,mode,started_at,ended_at "
            "FROM update_runs WHERE batch_id=? ORDER BY id",
            (batch_id,),
        )],
        "valuation_count": int(connection.execute("SELECT count(*) FROM valuation_daily").fetchone()[0]),
    }, ""


def _validate(rows: Mapping[str, Any], expected: Mapping[str, Mapping[str, str]]) -> tuple[str, str, int, list[dict[str, str]]]:
    target, status, mode, success_count, fail_count = rows["batch"]
    if not isinstance(target, str) or not DATE.fullmatch(target):
        return "batch_target_date_invalid", "", 0, []
    if status != "success" or mode not in ALLOWED_MODES or fail_count != 0:
        return "batch_not_clean_success", target, 0, []
    if rows["valuation_count"] != 0:
        return "formal_valuation_not_disabled", target, 0, []
    runs = rows["runs"]
    if len(runs) != 1:
        return "update_run_linkage_mismatch", target, 0, []
    run = runs[0]
    if (
        run[0] != rows["batch_id"] or run[1] != target or run[2] != status or run[3] != success_count or run[4] != fail_count
        or not isinstance(run[5], int) or not 0 <= run[5] <= 4
        or str(run[6] or "") or run[7] != mode or not str(run[8] or "") or not str(run[9] or "")
    ):
        return "update_run_linkage_mismatch", target, 0, []
    if success_count != len(expected):
        return "batch_not_clean_success", target, 0, []
    items = {str(row[0]): row for row in rows["items"]}
    receipts = {str(row[0]): row for row in rows["receipts"]}
    daily = {str(row[0]): row for row in rows["daily"]}
    if (
        len(rows["items"]) != len(expected) or len(rows["receipts"]) != len(expected) or len(rows["daily"]) != len(expected)
        or set(items) != set(expected) or set(receipts) != set(expected) or set(daily) != set(expected)
    ):
        return "first5_route_set_mismatch", target, 0, []
    safe_rows: list[dict[str, str]] = []
    for canonical in sorted(expected):
        item, receipt, daily_row = items[canonical], receipts[canonical], daily[canonical]
        item_digest = str(item[4] or "").lower()
        receipt_digest = str(receipt[8] or "").lower()
        daily_digest = str(daily_row[5] or "").lower()
        if (
            item[1] != target or item[2] != "updated" or str(item[3] or "")
            or receipt[1] != expected[canonical]["provider_code"] or receipt[2] != "PR"
            or receipt[3] != "accepted" or receipt[4] != "tushare_entitled" or receipt[5] != "index_daily"
            or receipt[6] != target or receipt[7] != target
            or daily_row[1] != expected[canonical]["provider_code"] or daily_row[2] != "PR"
            or daily_row[3] != target or daily_row[4] != "accepted"
            or not DIGEST.fullmatch(item_digest) or item_digest != receipt_digest or item_digest != daily_digest
        ):
            return "first5_receipt_or_identity_mismatch", target, 0, []
        safe_rows.append({"canonical_code": canonical, "receipt_digest": item_digest})
    return "", target, len(safe_rows), safe_rows


def _validate_scheduled_scope(rows: Mapping[str, Any], first5: Mapping[str, Mapping[str, str]]):
    from tools.historical_monitoring_scope import scope_at_batch_start
    from monitoring_scope_evidence import load_monitoring_routes

    runs = rows['runs']
    if len(runs) != 1:
        return 'update_run_linkage_mismatch', '', 0, []
    codes, error = scope_at_batch_start(runs[0][8])
    if error:
        return error, '', 0, []
    if not set(first5).issubset(codes):
        return 'first5_route_set_mismatch', '', 0, []
    if set(codes) == set(first5):
        return _validate(rows, first5)
    routes, error = load_monitoring_routes()
    if error or not set(codes).issubset(routes):
        return error or 'scheduled_route_manifest_mismatch', '', 0, []
    expected = {code: routes[code] for code in codes}
    if any(expected[code]['provider_code'] != first5[code]['provider_code'] for code in first5):
        return 'first5_receipt_or_identity_mismatch', '', 0, []
    error, target, _, safe_rows = _validate(rows, expected)
    if error:
        return error, target, 0, []
    # Retain the first-five receipt schema while requiring the WHOLE admitted
    # scheduled batch to pass. Never accept a valid subset of a broken batch.
    subset = [row for row in safe_rows if row['canonical_code'] in first5]
    return '', target, len(subset), subset


def audit(batch_id: str, *, database: Path = DATABASE, now: datetime | None = None,
          historical_replay: bool = False) -> dict[str, object]:
    checked_at = now or datetime.now(timezone.utc)
    completed_at = checked_at.replace(microsecond=0).isoformat().replace("+00:00", "Z")
    expected, error = _routes()
    target, receipt_count, safe_rows = "", 0, []
    if not error:
        try:
            connection = sqlite3.connect(f"file:{Path(database).resolve().as_posix()}?mode=ro", uri=True)
            try:
                connection.execute('PRAGMA query_only=ON')
                connection.execute('BEGIN')
                rows, error = _read_batch(connection, batch_id)
            finally:
                connection.close()
        except sqlite3.Error:
            rows, error = {}, "audit_database_unavailable"
    if not error:
        verdict = verify_first5_tushare_license_bundle(ROUTES, BUNDLE, checked_at)
        if verdict.license_status != "tushare_entitled":
            error = "license_evidence_unverified"
    if not error:
        error, target, receipt_count, safe_rows = _validate_scheduled_scope(rows, expected)
        if error:
            try:
                from tools.cohort_projection import inspect_scheduled_projection, inspect_scheduled_history
                if historical_replay:
                    # Only the resolver consumes replayed historical evidence;
                    # it must match the original passed digest before using it.
                    target = rows['batch'][0]
                    recovered = inspect_scheduled_history(Path(database).resolve().parents[1], target, batch_id=batch_id)
                else:
                    recovered = inspect_scheduled_projection(Path(database).resolve().parents[1], target, batch_id=batch_id)
                if recovered is not None:
                    safe_rows = [dict(row, complete_scope_value_digest=recovered['value_digest'])
                                 for row in recovered['receipt_rows'] if row['canonical_code'] in expected]
                    if len(safe_rows) != len(expected):
                        raise ValueError('complete_scheduled_first5_missing')
                    receipt_count, error = len(safe_rows), ''
            except (OSError, ValueError, sqlite3.Error):
                error = 'complete_scheduled_projection_invalid'
    evidence = {
        "batch_id": batch_id,
        "routes_manifest_sha256": _sha256(ROUTES.read_bytes()) if ROUTES.exists() else "",
        "target_trade_date": target,
        "receipt_rows": safe_rows,
        "status": "pass" if not error else "fail",
        "error_code": error,
    }
    return {
        "schema": "guanlan-first5-monitoring-audit-v1",
        "batch_id": batch_id,
        "trade_date": target or "00000000",
        "status": "pass" if not error else "fail",
        "error_code": error,
        "exit_code": 0 if not error else 1,
        "completed_at": completed_at,
        "monitoring_only": True,
        "formal_valuation": "disabled",
        "route_count": len(expected),
        "receipt_count": receipt_count,
        "evidence_digest": _sha256(_canonical(evidence)),
    }


def latest_scheduled_batch_id(trade_date: str, *, database: Path = DATABASE) -> str | None:
    """Return only the newest scheduled first-five batch for one target date.

    This lookup is intentionally read-only and performs no provider, credential or
    market-data work.  The scheduled PowerShell wrapper uses it so its audit record
    is bound to the same batch that was written by the after-close worker.
    """
    if not DATE.fullmatch(trade_date):
        return None
    try:
        connection = sqlite3.connect(f"file:{Path(database).resolve().as_posix()}?mode=ro", uri=True)
        try:
            row = connection.execute(
                """SELECT batch_id FROM daily_update_batches
                     WHERE target_trade_date=? AND mode='scheduled'
                     ORDER BY started_at DESC LIMIT 1""",
                (trade_date,),
            ).fetchone()
        finally:
            connection.close()
    except sqlite3.Error:
        return None
    batch_id = str(row[0] or "") if row is not None else ""
    return batch_id if re.fullmatch(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", batch_id) else None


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


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Audit one first-five monitoring batch without writing market data.")
    selection = parser.add_mutually_exclusive_group(required=True)
    selection.add_argument("--batch-id")
    selection.add_argument("--latest-scheduled-trade-date")
    args = parser.parse_args(argv)
    batch_id = args.batch_id or latest_scheduled_batch_id(args.latest_scheduled_trade_date)
    if batch_id is None:
        print(json.dumps({"status": "fail", "error_code": "scheduled_batch_missing", "trade_date": args.latest_scheduled_trade_date}, sort_keys=True))
        return 1
    result = audit(batch_id)
    output = AUDIT_DIRECTORY / f"first5-monitoring-audit-{result['trade_date']}-{batch_id}.json"
    _atomic_write(output, result)
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    return int(result["exit_code"])


if __name__ == "__main__":
    raise SystemExit(main())
