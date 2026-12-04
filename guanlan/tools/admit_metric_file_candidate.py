"""Admit an audited metric-file candidate into an immutable research layer.

This is deliberately separate from candidate import and from formal valuation.
It requires an exact, externally prepared review manifest.  Admission makes
the dated fields available to the research adapter; it does not enable a
formal valuation conclusion or rewrite the provider/source tables.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from tools.audit_metric_file_candidate import audit_snapshot
from tools.import_metric_candidate_file import FIELDS, HARD_REJECT, UNITS


SCHEMA = "guanlan.metric-file-admission.v1"
REQUIRED = {
    "schema", "snapshot_digest", "index_code", "review_evidence_id",
    "reviewed_by", "reviewed_at", "source_license_evidence_id",
    "definition_id", "source_license_accepted", "definition_accepted",
    "pit_accepted", "model_accepted", "formal_valuation",
}


class MetricAdmissionError(ValueError):
    pass


def _canonical(value: object) -> bytes:
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")


def _review_time(value: object) -> str:
    if not isinstance(value, str) or not value.strip():
        raise MetricAdmissionError("reviewed_at_invalid")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as error:
        raise MetricAdmissionError("reviewed_at_invalid") from error
    if parsed.tzinfo is None:
        raise MetricAdmissionError("reviewed_at_timezone_required")
    return parsed.astimezone(timezone.utc).isoformat()


def validate_review(raw: bytes) -> dict[str, object]:
    try:
        review = json.loads(raw.decode("utf-8-sig"))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise MetricAdmissionError("review_manifest_invalid") from error
    if not isinstance(review, dict) or set(review) != REQUIRED:
        raise MetricAdmissionError("review_manifest_invalid")
    if review.get("schema") != SCHEMA or review.get("formal_valuation") is not False:
        raise MetricAdmissionError("review_manifest_invalid")
    code = review.get("index_code")
    digest = review.get("snapshot_digest")
    if (
        not isinstance(code, str) or not code or code != code.strip()
        or code.upper() in HARD_REJECT
        or not isinstance(digest, str) or len(digest) != 64
        or any(character not in "0123456789abcdef" for character in digest)
    ):
        raise MetricAdmissionError("review_identity_invalid")
    for key in (
        "review_evidence_id", "reviewed_by", "source_license_evidence_id",
        "definition_id",
    ):
        if not isinstance(review.get(key), str) or not review[key].strip():
            raise MetricAdmissionError("review_manifest_invalid")
    for key in (
        "source_license_accepted", "definition_accepted", "pit_accepted",
        "model_accepted",
    ):
        if not isinstance(review.get(key), bool):
            raise MetricAdmissionError("review_manifest_invalid")
    if not review["source_license_accepted"]:
        raise MetricAdmissionError("source_license_not_accepted")
    if not review["definition_accepted"]:
        raise MetricAdmissionError("metric_definition_not_accepted")
    if not review["model_accepted"]:
        raise MetricAdmissionError("model_review_not_accepted")
    review["reviewed_at"] = _review_time(review["reviewed_at"])
    return review


def ensure_schema(connection: sqlite3.Connection) -> None:
    connection.executescript(
        """
        CREATE TABLE IF NOT EXISTS metric_file_admission(
          admission_digest TEXT PRIMARY KEY,
          snapshot_digest TEXT NOT NULL,
          index_code TEXT NOT NULL,
          review_evidence_id TEXT NOT NULL,
          reviewed_at TEXT NOT NULL,
          review_payload TEXT NOT NULL,
          admitted_at TEXT NOT NULL,
          formal_valuation INTEGER NOT NULL CHECK(formal_valuation = 0),
          UNIQUE(snapshot_digest, review_evidence_id)
        );
        CREATE INDEX IF NOT EXISTS idx_metric_file_admission_identity
          ON metric_file_admission(index_code, reviewed_at, admitted_at);
        CREATE TABLE IF NOT EXISTS metric_file_admitted_daily(
          admission_digest TEXT NOT NULL,
          index_code TEXT NOT NULL,
          trade_date TEXT NOT NULL,
          metric TEXT NOT NULL,
          value REAL,
          unit TEXT NOT NULL,
          data_status TEXT NOT NULL CHECK(data_status IN ('normal','missing')),
          missing_reason TEXT NOT NULL,
          definition_id TEXT NOT NULL,
          data_source TEXT NOT NULL,
          license_evidence_id TEXT NOT NULL,
          pit_eligible INTEGER NOT NULL CHECK(pit_eligible IN (0,1)),
          PRIMARY KEY(admission_digest, trade_date, metric),
          FOREIGN KEY(admission_digest) REFERENCES metric_file_admission(admission_digest)
        );
        CREATE INDEX IF NOT EXISTS idx_metric_file_admitted_lookup
          ON metric_file_admitted_daily(index_code, trade_date, metric);
        """
    )


def admit(
    connection: sqlite3.Connection,
    snapshot_digest: str,
    review: dict[str, object],
    admitted_at: str | None = None,
) -> dict[str, object]:
    if snapshot_digest != review.get("snapshot_digest"):
        raise MetricAdmissionError("review_snapshot_mismatch")
    audit = audit_snapshot(connection, snapshot_digest)
    if audit.get("status") != "candidate_verified":
        raise MetricAdmissionError(str(audit.get("error_code") or "candidate_not_verified"))
    stored = connection.execute(
        "SELECT index_code,payload FROM metric_file_candidate_snapshot "
        "WHERE snapshot_digest=?", (snapshot_digest,),
    ).fetchone()
    if stored is None:
        raise MetricAdmissionError("candidate_snapshot_missing")
    code, payload_text = stored
    payload = json.loads(payload_text)
    if code != review.get("index_code") or payload.get("index_code") != code:
        raise MetricAdmissionError("review_identity_mismatch")
    if review.get("source_license_evidence_id") != payload.get("license_evidence_id"):
        raise MetricAdmissionError("source_license_evidence_mismatch")
    if review.get("definition_id") != payload.get("definition_id"):
        raise MetricAdmissionError("metric_definition_mismatch")
    if review.get("pit_accepted") and not payload.get("pit_eligible"):
        raise MetricAdmissionError("pit_evidence_not_candidate_eligible")
    review_raw = _canonical(review)
    admission_digest = hashlib.sha256(review_raw).hexdigest()
    ensure_schema(connection)
    existing = connection.execute(
        "SELECT review_payload FROM metric_file_admission WHERE admission_digest=?",
        (admission_digest,),
    ).fetchone()
    review_text = review_raw.decode("utf-8")
    if existing is not None:
        if existing[0] != review_text:
            raise MetricAdmissionError("admission_digest_collision")
        count = connection.execute(
            "SELECT COUNT(*) FROM metric_file_admitted_daily WHERE admission_digest=?",
            (admission_digest,),
        ).fetchone()[0]
        return {
            "status": "already_admitted", "admission_digest": admission_digest,
            "index_code": code, "daily_metric_rows": count,
            "pit_eligible": bool(review["pit_accepted"]), "formal_valuation": False,
        }
    timestamp = admitted_at or datetime.now(timezone.utc).isoformat()
    connection.execute(
        "INSERT INTO metric_file_admission VALUES(?,?,?,?,?,?,?,0)",
        (
            admission_digest, snapshot_digest, code, review["review_evidence_id"],
            review["reviewed_at"], review_text, timestamp,
        ),
    )
    rows = payload["rows"]
    materialized = []
    for row in rows:
        for field in FIELDS:
            materialized.append((
                admission_digest, code, row["trade_date"], field, row[field],
                UNITS[field], row["data_status"], row["missing_reason"],
                payload["definition_id"], payload["data_source"],
                payload["license_evidence_id"], int(bool(review["pit_accepted"])),
            ))
    connection.executemany(
        "INSERT INTO metric_file_admitted_daily VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
        materialized,
    )
    return {
        "status": "admitted_research_only", "admission_digest": admission_digest,
        "index_code": code, "daily_metric_rows": len(materialized),
        "pit_eligible": bool(review["pit_accepted"]), "formal_valuation": False,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", required=True, type=Path)
    parser.add_argument("--digest", required=True)
    parser.add_argument("--review", required=True, type=Path)
    args = parser.parse_args()
    try:
        review = validate_review(args.review.read_bytes())
        connection = sqlite3.connect(args.db)
        try:
            connection.execute("PRAGMA foreign_keys=ON")
            with connection:
                result = admit(connection, args.digest, review)
        finally:
            connection.close()
    except (OSError, sqlite3.Error, MetricAdmissionError, json.JSONDecodeError) as error:
        print(json.dumps({
            "status": "restricted", "error_code": str(error),
            "formal_valuation": False,
        }, ensure_ascii=False, sort_keys=True))
        return 1
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
