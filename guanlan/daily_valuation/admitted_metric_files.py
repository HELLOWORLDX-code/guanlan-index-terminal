"""Verified reader for independently admitted metric-file snapshots."""
from __future__ import annotations

import hashlib
import json
import sqlite3

from tools.admit_metric_file_candidate import validate_review
from tools.audit_metric_file_candidate import audit_snapshot
from tools.import_metric_candidate_file import FIELDS, UNITS


def _canonical(value: object) -> bytes:
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")


def read_admitted_metric_files(
    connection: sqlite3.Connection, code: str
) -> tuple[dict[str, dict[str, dict[str, object]]], str | None]:
    """Return latest reviewed values per day/field or fail the layer closed.

    Accepted provider monitoring remains a separate, higher-priority source in
    ``service.read_rows``.  This reader never changes formal-valuation state.
    """
    tables = {
        str(row[0]) for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        )
    }
    required = {
        "metric_file_candidate_snapshot", "metric_file_admission",
        "metric_file_admitted_daily", "index_daily",
    }
    if not required.issubset(tables):
        return {}, None
    admissions = connection.execute(
        "SELECT admission_digest,snapshot_digest,index_code,review_evidence_id,"
        "reviewed_at,review_payload,admitted_at,formal_valuation "
        "FROM metric_file_admission WHERE index_code=? "
        "ORDER BY reviewed_at,admitted_at,admission_digest", (code,),
    ).fetchall()
    result: dict[str, dict[str, dict[str, object]]] = {}
    for stored in admissions:
        (
            admission_digest, snapshot_digest, stored_code, review_evidence_id,
            reviewed_at, review_payload, admitted_at, formal,
        ) = stored
        try:
            review = validate_review(str(review_payload).encode("utf-8"))
        except (ValueError, TypeError):
            return {}, "admitted_metric_review_invalid"
        if (
            stored_code != code
            or formal != 0
            or review.get("snapshot_digest") != snapshot_digest
            or review.get("index_code") != code
            or review.get("review_evidence_id") != review_evidence_id
            or review.get("reviewed_at") != reviewed_at
            or hashlib.sha256(_canonical(review)).hexdigest() != admission_digest
        ):
            return {}, "admitted_metric_admission_mismatch"
        audit = audit_snapshot(connection, snapshot_digest)
        if audit.get("status") != "candidate_verified":
            return {}, "admitted_metric_candidate_invalid"
        candidate_row = connection.execute(
            "SELECT payload FROM metric_file_candidate_snapshot WHERE snapshot_digest=?",
            (snapshot_digest,),
        ).fetchone()
        if candidate_row is None:
            return {}, "admitted_metric_candidate_missing"
        try:
            candidate = json.loads(candidate_row[0])
        except (TypeError, json.JSONDecodeError):
            return {}, "admitted_metric_candidate_invalid"
        expected: dict[tuple[str, str], tuple[object, ...]] = {}
        for source_row in candidate["rows"]:
            for metric in FIELDS:
                expected[(source_row["trade_date"], metric)] = (
                    source_row[metric], UNITS[metric], source_row["data_status"],
                    source_row["missing_reason"], candidate["definition_id"],
                    candidate["data_source"], candidate["license_evidence_id"],
                    int(bool(review["pit_accepted"])),
                )
        rows = connection.execute(
            "SELECT trade_date,metric,value,unit,data_status,missing_reason,"
            "definition_id,data_source,license_evidence_id,pit_eligible "
            "FROM metric_file_admitted_daily WHERE admission_digest=? "
            "ORDER BY trade_date,metric", (admission_digest,),
        ).fetchall()
        actual = {(row[0], row[1]): tuple(row[2:]) for row in rows}
        if actual != expected:
            return {}, "admitted_metric_materialization_mismatch"
        for row in rows:
            (
                trade_date, metric, value, unit, status, missing_reason,
                definition_id, data_source, license_id, pit_eligible,
            ) = row
            result.setdefault(trade_date, {})[metric] = {
                "value": value,
                "unit": unit,
                "data_status": status,
                "missing_reason": missing_reason,
                "definition_id": definition_id,
                "data_source": data_source,
                "license_evidence_id": license_id,
                "pit_eligible": bool(pit_eligible),
                "admission_digest": admission_digest,
                "admitted_at": admitted_at,
            }
    return result, None
