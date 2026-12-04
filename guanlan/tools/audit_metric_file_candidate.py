"""Read-only integrity and coverage audit for imported metric candidates."""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import sqlite3
from pathlib import Path

from tools.import_metric_candidate_file import FIELDS, HARD_REJECT, SCHEMA, UNITS


def _canonical(value: object) -> bytes:
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")


def _restricted(reason: str) -> dict[str, object]:
    return {
        "status": "restricted",
        "error_code": reason,
        "formal_valuation": False,
    }


def audit_snapshot(connection: sqlite3.Connection, digest: str) -> dict[str, object]:
    tables = {
        row[0] for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        )
    }
    if not {"metric_file_candidate_snapshot", "index_daily"}.issubset(tables):
        return _restricted("candidate_store_unavailable")
    stored = connection.execute(
        "SELECT index_code,first_trade_date,last_trade_date,row_count,payload,"
        "csv_digest,manifest_digest,formal_valuation "
        "FROM metric_file_candidate_snapshot WHERE snapshot_digest=?",
        (digest,),
    ).fetchone()
    if stored is None:
        return _restricted("candidate_snapshot_missing")
    code, first_date, last_date, row_count, payload_text, csv_digest, manifest_digest, formal = stored
    try:
        payload = json.loads(payload_text)
    except (TypeError, json.JSONDecodeError):
        return _restricted("candidate_payload_invalid")
    expected_keys = {
        "schema", "index_code", "variant", "pit_eligible", "coverage_complete",
        "formal_valuation", "data_source", "license_evidence_id", "definition_id",
        "units", "rows", "snapshot_digest", "csv_digest", "manifest_digest",
    }
    if not isinstance(payload, dict) or set(payload) != expected_keys:
        return _restricted("candidate_payload_invalid")
    if (
        payload.get("schema") != SCHEMA
        or payload.get("index_code") != code
        or str(code).upper() in HARD_REJECT
        or payload.get("variant") != "PR"
        or payload.get("units") != UNITS
        or payload.get("formal_valuation") is not False
        or formal != 0
        or payload.get("snapshot_digest") != digest
        or payload.get("csv_digest") != csv_digest
        or payload.get("manifest_digest") != manifest_digest
        or not isinstance(payload.get("pit_eligible"), bool)
        or not isinstance(payload.get("coverage_complete"), bool)
    ):
        return _restricted("candidate_metadata_mismatch")
    base = {
        key: value for key, value in payload.items()
        if key not in {"snapshot_digest", "csv_digest", "manifest_digest"}
    }
    if hashlib.sha256(_canonical(base)).hexdigest() != digest:
        return _restricted("candidate_digest_mismatch")
    rows = payload.get("rows")
    if not isinstance(rows, list) or not rows or len(rows) != row_count:
        return _restricted("candidate_row_count_mismatch")
    field_counts = {field: 0 for field in FIELDS}
    negative_pe = {"pe_ttm": 0, "pe_lyr": 0}
    missing_rows = 0
    dates: list[str] = []
    previous = ""
    expected_row_keys = {"trade_date", *FIELDS, "data_status", "missing_reason"}
    for row in rows:
        if not isinstance(row, dict) or set(row) != expected_row_keys:
            return _restricted("candidate_row_invalid")
        day = row.get("trade_date")
        if not isinstance(day, str) or len(day) != 8 or not day.isdigit() or day <= previous:
            return _restricted("candidate_date_order_invalid")
        previous = day
        dates.append(day)
        values = []
        for field in FIELDS:
            value = row.get(field)
            if value is not None and (not isinstance(value, (int, float)) or not math.isfinite(value)):
                return _restricted("candidate_metric_invalid")
            values.append(value)
            if value is not None:
                field_counts[field] += 1
                if field in negative_pe and value < 0:
                    negative_pe[field] += 1
        status, reason = row.get("data_status"), row.get("missing_reason")
        if status == "normal":
            if all(value is None for value in values) or reason != "":
                return _restricted("candidate_normal_row_invalid")
        elif status == "missing":
            if any(value is not None for value in values) or not isinstance(reason, str) or not reason.strip():
                return _restricted("candidate_missing_row_invalid")
            missing_rows += 1
        else:
            return _restricted("candidate_status_invalid")
    if dates[0] != first_date or dates[-1] != last_date:
        return _restricted("candidate_date_bounds_mismatch")
    price_dates = {
        str(row[0]) for row in connection.execute(
            "SELECT trade_date FROM index_daily WHERE code=? AND trade_date>=? AND trade_date<=?",
            (code, first_date, last_date),
        )
    }
    candidate_dates = set(dates)
    if not candidate_dates.issubset(price_dates):
        return _restricted("candidate_contains_non_trading_date")
    if payload["coverage_complete"] and candidate_dates != price_dates:
        return _restricted("trading_day_coverage_incomplete")
    return {
        "status": "candidate_verified",
        "index_code": code,
        "snapshot_digest": digest,
        "first_trade_date": first_date,
        "last_trade_date": last_date,
        "trading_days": row_count,
        "normal_days": row_count - missing_rows,
        "missing_days": missing_rows,
        "field_coverage_days": field_counts,
        "negative_pe_days": negative_pe,
        "pit_eligible": payload["pit_eligible"],
        "coverage_complete": payload["coverage_complete"],
        "formal_valuation": False,
        "promotion": "separate_source_definition_pit_and_model_acceptance_required",
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", required=True, type=Path)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--digest")
    group.add_argument("--code")
    args = parser.parse_args()
    connection = sqlite3.connect(f"file:{args.db.as_posix()}?mode=ro", uri=True)
    try:
        connection.execute("PRAGMA query_only=ON")
        digest = args.digest
        if digest is None:
            row = connection.execute(
                "SELECT snapshot_digest FROM metric_file_candidate_snapshot "
                "WHERE index_code=? ORDER BY imported_at DESC,rowid DESC LIMIT 1",
                (args.code,),
            ).fetchone()
            digest = None if row is None else row[0]
        result = _restricted("candidate_snapshot_missing") if digest is None else audit_snapshot(connection, digest)
    finally:
        connection.close()
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    return 0 if result["status"] == "candidate_verified" else 1


if __name__ == "__main__":
    raise SystemExit(main())
