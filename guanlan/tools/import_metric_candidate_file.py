"""Import reviewed daily index metrics into an immutable candidate layer.

This tool never writes ``index_metrics_daily`` or ``valuation_daily``.  A
candidate still needs separate source admission, definition/PIT review and an
independent promotion step before it can affect charts or conclusions.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import math
import sqlite3
from datetime import datetime, timezone
from pathlib import Path


SCHEMA = "guanlan.metric-file-candidate.v1"
FIELDS = ("pe_ttm", "pe_lyr", "pb", "ps_ttm", "dividend_yield")
CSV_COLUMNS = ("index_code", "trade_date", *FIELDS, "data_status", "missing_reason")
UNITS = {
    "pe_ttm": "ratio_x",
    "pe_lyr": "ratio_x",
    "pb": "ratio_x",
    "ps_ttm": "ratio_x",
    "dividend_yield": "percent",
}
HARD_REJECT = {"930903", "930903.CSI", "930903.SH", "930903.SZ", "CSI930903"}


class CandidateImportError(ValueError):
    pass


def _digest(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _date(value: str) -> str:
    if len(value) != 8 or not value.isdigit():
        raise CandidateImportError("trade_date_invalid")
    try:
        datetime.strptime(value, "%Y%m%d")
    except ValueError as error:
        raise CandidateImportError("trade_date_invalid") from error
    return value


def _number(field: str, value: str) -> float | None:
    if value == "":
        return None
    try:
        number = float(value)
    except ValueError as error:
        raise CandidateImportError(f"{field}_invalid") from error
    if not math.isfinite(number):
        raise CandidateImportError(f"{field}_invalid")
    if field in {"pb", "ps_ttm"} and number <= 0:
        raise CandidateImportError(f"{field}_non_positive")
    if field in {"pe_ttm", "pe_lyr"} and number == 0:
        raise CandidateImportError(f"{field}_zero_placeholder")
    if field == "dividend_yield" and number < 0:
        raise CandidateImportError("dividend_yield_negative")
    return number


def validate(csv_raw: bytes, manifest_raw: bytes) -> dict[str, object]:
    try:
        manifest = json.loads(manifest_raw.decode("utf-8-sig"))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise CandidateImportError("manifest_invalid") from error
    required = {
        "schema", "index_code", "data_source", "license_evidence_id",
        "definition_id", "variant", "units", "csv_sha256",
        "pit_eligible", "coverage_complete", "formal_valuation",
    }
    if not isinstance(manifest, dict) or set(manifest) != required:
        raise CandidateImportError("manifest_invalid")
    code = manifest.get("index_code")
    if not isinstance(code, str) or not code or code != code.strip() or code.upper() in HARD_REJECT:
        raise CandidateImportError("index_identity_invalid")
    if manifest.get("schema") != SCHEMA or manifest.get("variant") != "PR":
        raise CandidateImportError("manifest_invalid")
    if manifest.get("units") != UNITS:
        raise CandidateImportError("metric_units_invalid")
    if manifest.get("csv_sha256") != _digest(csv_raw):
        raise CandidateImportError("csv_digest_mismatch")
    if manifest.get("formal_valuation") is not False:
        raise CandidateImportError("formal_valuation_forbidden")
    if not isinstance(manifest.get("pit_eligible"), bool):
        raise CandidateImportError("pit_state_invalid")
    if not isinstance(manifest.get("coverage_complete"), bool):
        raise CandidateImportError("coverage_state_invalid")
    for key in ("data_source", "license_evidence_id", "definition_id"):
        if not isinstance(manifest.get(key), str) or not manifest[key].strip():
            raise CandidateImportError("manifest_invalid")
    try:
        text = csv_raw.decode("utf-8-sig")
    except UnicodeDecodeError as error:
        raise CandidateImportError("csv_encoding_invalid") from error
    reader = csv.DictReader(io.StringIO(text, newline=""))
    if tuple(reader.fieldnames or ()) != CSV_COLUMNS:
        raise CandidateImportError("csv_header_invalid")
    rows: list[dict[str, object]] = []
    previous = ""
    for source in reader:
        if set(source) != set(CSV_COLUMNS) or source["index_code"] != code:
            raise CandidateImportError("index_identity_mismatch")
        trade_date = _date(source["trade_date"])
        if trade_date <= previous:
            raise CandidateImportError("trade_dates_not_strictly_increasing")
        previous = trade_date
        metrics = {field: _number(field, source[field]) for field in FIELDS}
        status = source["data_status"]
        missing_reason = source["missing_reason"]
        if status == "normal":
            if all(value is None for value in metrics.values()):
                raise CandidateImportError("normal_metric_row_empty")
            if missing_reason:
                raise CandidateImportError("normal_row_has_missing_reason")
        elif status == "missing":
            if any(value is not None for value in metrics.values()):
                raise CandidateImportError("missing_row_has_metric_value")
            if not missing_reason.strip():
                raise CandidateImportError("missing_reason_required")
        else:
            raise CandidateImportError("data_status_invalid")
        rows.append({
            "trade_date": trade_date,
            **metrics,
            "data_status": status,
            "missing_reason": missing_reason,
        })
    if not rows:
        raise CandidateImportError("candidate_empty")
    payload = {
        "schema": SCHEMA,
        "index_code": code,
        "variant": "PR",
        "pit_eligible": manifest["pit_eligible"],
        "coverage_complete": manifest["coverage_complete"],
        "formal_valuation": False,
        "data_source": manifest["data_source"],
        "license_evidence_id": manifest["license_evidence_id"],
        "definition_id": manifest["definition_id"],
        "units": UNITS,
        "rows": rows,
    }
    payload_raw = json.dumps(
        payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    payload["snapshot_digest"] = _digest(payload_raw)
    payload["csv_digest"] = _digest(csv_raw)
    payload["manifest_digest"] = _digest(manifest_raw)
    return payload


def ensure_schema(connection: sqlite3.Connection) -> None:
    connection.executescript(
        """
        CREATE TABLE IF NOT EXISTS metric_file_candidate_snapshot(
          snapshot_digest TEXT PRIMARY KEY,
          index_code TEXT NOT NULL,
          first_trade_date TEXT NOT NULL,
          last_trade_date TEXT NOT NULL,
          row_count INTEGER NOT NULL CHECK(row_count > 0),
          payload TEXT NOT NULL,
          csv_digest TEXT NOT NULL,
          manifest_digest TEXT NOT NULL,
          imported_at TEXT NOT NULL,
          formal_valuation INTEGER NOT NULL CHECK(formal_valuation = 0)
        );
        CREATE INDEX IF NOT EXISTS idx_metric_file_candidate_identity_dates
          ON metric_file_candidate_snapshot(index_code, first_trade_date, last_trade_date);
        """
    )


def save(connection: sqlite3.Connection, payload: dict[str, object], imported_at: str | None = None) -> str:
    digest = str(payload["snapshot_digest"])
    rows = payload["rows"]
    assert isinstance(rows, list)
    tables = {
        row[0] for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        )
    }
    if "index_daily" not in tables:
        raise CandidateImportError("price_calendar_unavailable")
    price_columns = {
        row[1] for row in connection.execute("PRAGMA table_info(index_daily)")
    }
    if not {"code", "trade_date"}.issubset(price_columns):
        raise CandidateImportError("price_calendar_invalid")
    candidate_dates = {str(row["trade_date"]) for row in rows}
    first_date, last_date = rows[0]["trade_date"], rows[-1]["trade_date"]
    price_dates = {
        str(row[0]) for row in connection.execute(
            "SELECT trade_date FROM index_daily "
            "WHERE code=? AND trade_date>=? AND trade_date<=? ORDER BY trade_date",
            (payload["index_code"], first_date, last_date),
        )
    }
    if not candidate_dates.issubset(price_dates):
        raise CandidateImportError("candidate_contains_non_trading_date")
    if payload.get("coverage_complete") is True and candidate_dates != price_dates:
        raise CandidateImportError("trading_day_coverage_incomplete")
    ensure_schema(connection)
    existing = connection.execute(
        "SELECT payload FROM metric_file_candidate_snapshot WHERE snapshot_digest=?", (digest,)
    ).fetchone()
    body = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    if existing is not None:
        if existing[0] != body:
            raise CandidateImportError("snapshot_digest_collision")
        return "already_present"
    connection.execute(
        "INSERT INTO metric_file_candidate_snapshot VALUES(?,?,?,?,?,?,?,?,?,0)",
        (
            digest, payload["index_code"], first_date, last_date,
            len(rows), body, payload["csv_digest"], payload["manifest_digest"],
            imported_at or datetime.now(timezone.utc).isoformat(),
        ),
    )
    return "imported_candidate"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--csv", required=True, type=Path)
    parser.add_argument("--manifest", required=True, type=Path)
    parser.add_argument("--db", required=True, type=Path)
    args = parser.parse_args()
    try:
        payload = validate(args.csv.read_bytes(), args.manifest.read_bytes())
        connection = sqlite3.connect(args.db)
        try:
            with connection:
                status = save(connection, payload)
        finally:
            connection.close()
    except (OSError, sqlite3.Error, CandidateImportError) as error:
        print(json.dumps({"status": "restricted", "error_code": str(error)}, ensure_ascii=False))
        return 1
    print(json.dumps({
        "status": status,
        "index_code": payload["index_code"],
        "row_count": len(payload["rows"]),
        "snapshot_digest": payload["snapshot_digest"],
        "formal_valuation": False,
    }, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
