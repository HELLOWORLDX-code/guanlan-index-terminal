"""Audit accumulated CSI indicator workbooks as rolling daily candidates.

This reader never resolves source revisions by file time, never fills missing
days and never maps PE1/PE2/DP1/DP2 to admitted valuation metrics.
"""
from __future__ import annotations

import argparse
from datetime import date
import hashlib
import json
from pathlib import Path
import re
import sqlite3
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.collect_csi_indicator_candidates import (
    ROUTES, controlled_codes, source_identity_map,
)
from tools.probe_csi_indicator import SOURCE_FIELDS, parse


ARCHIVE = ROOT / "data/source_candidates/csi_indicator"


def merge_observations(artifacts: list[dict]) -> list[dict]:
    """Merge exact source observations while retaining every revision."""
    by_date: dict[str, dict[str, dict[float, set[str]]]] = {}
    for artifact in artifacts:
        digest = artifact["sha256"]
        for observation in artifact["observations"]:
            fields = by_date.setdefault(
                observation["tradeDate"], {field: {} for field in SOURCE_FIELDS}
            )
            if set(observation["sourceValues"]) != set(SOURCE_FIELDS):
                raise ValueError("indicator_source_fields_changed")
            for field, value in observation["sourceValues"].items():
                fields[field].setdefault(value, set()).add(digest)
    rows = []
    for day, fields in sorted(by_date.items()):
        conflicts = [field for field, variants in fields.items() if len(variants) > 1]
        rows.append({
            "tradeDate": day,
            "sourceValues": {
                field: next(iter(variants)) if len(variants) == 1 else None
                for field, variants in fields.items()
            },
            "variants": {
                field: [
                    {"value": value, "artifactSha256s": sorted(digests)}
                    for value, digests in sorted(variants.items())
                ]
                for field, variants in fields.items()
            },
            "conflictingFields": conflicts,
            "status": "source_revision_conflict" if conflicts else "candidate_only",
        })
    return rows


def _read_price_dates(db_path: Path, code: str, first: str, last: str) -> set[str]:
    uri = f"file:{db_path.resolve().as_posix()}?mode=ro"
    connection = sqlite3.connect(uri, uri=True)
    try:
        tables = {row[0] for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        )}
        if "index_daily" not in tables:
            raise ValueError("price_calendar_unavailable")
        return {str(row[0]) for row in connection.execute(
            "SELECT trade_date FROM index_daily WHERE code=? AND trade_date>=? "
            "AND trade_date<=? ORDER BY trade_date", (code, first, last)
        )}
    finally:
        connection.close()


def audit_source(
    archive: Path, source_code: str, canonical_code: str, today: date,
    db_path: Path | None = None,
) -> tuple[dict, list[dict]]:
    paths = sorted((archive / source_code).glob(f"*/{source_code}indicator.xls"))
    if not paths:
        raise ValueError("indicator_history_empty")
    artifacts = []
    summaries = []
    for path in paths:
        digest = path.parent.name
        if (not re.fullmatch(r"[0-9a-f]{64}", digest) or path.is_symlink()
                or path.parent.is_symlink()):
            raise ValueError("indicator_history_path_invalid")
        raw = path.read_bytes()
        if hashlib.sha256(raw).hexdigest() != digest:
            raise ValueError("indicator_history_hash_mismatch")
        parsed = parse(raw, today, source_code, canonical_code)
        artifacts.append(parsed)
        summaries.append({
            "sha256": digest, "firstDate": parsed["firstDate"],
            "lastDate": parsed["lastDate"], "recordCount": parsed["recordCount"],
        })
    rows = merge_observations(artifacts)
    dates = {row["tradeDate"] for row in rows}
    result = {
        "indexCode": canonical_code, "sourceCode": source_code,
        "status": "candidate_only", "formalValuation": False,
        "pointInTimeEligible": False, "artifactCount": len(artifacts),
        "recordCount": len(rows), "firstDate": rows[0]["tradeDate"],
        "lastDate": rows[-1]["tradeDate"],
        "conflictDays": sum(bool(row["conflictingFields"]) for row in rows),
        "artifacts": summaries,
    }
    if db_path is not None:
        price_dates = _read_price_dates(
            db_path, canonical_code, result["firstDate"].replace("-", ""),
            result["lastDate"].replace("-", ""),
        )
        normalized = {day.replace("-", "") for day in dates}
        result["calendarAudit"] = {
            "priceTradingDays": len(price_dates),
            "candidateTradingDays": len(normalized),
            "missingCandidateDays": sorted(price_dates - normalized),
            "nonTradingCandidateDays": sorted(normalized - price_dates),
            "complete": normalized == price_dates,
        }
    return result, rows


def audit_archive(
    archive: Path, routes: Path, today: date, db_path: Path | None = None,
    requested_code: str | None = None,
) -> tuple[dict, dict[str, list[dict]]]:
    identities = source_identity_map(controlled_codes(routes))
    source_codes = sorted(path.name for path in archive.iterdir() if path.is_dir())
    reports = []
    observations = {}
    for source in source_codes:
        canonical = identities.get(source, set())
        if requested_code and requested_code not in canonical:
            continue
        if len(canonical) != 1:
            reports.append({
                "sourceCode": source, "status": "ambiguous_source_identity",
                "candidateCanonicalCodes": sorted(canonical),
            })
            continue
        code = next(iter(canonical))
        report, rows = audit_source(archive, source, code, today, db_path)
        reports.append(report)
        observations[code] = rows
    if requested_code and requested_code not in observations:
        raise ValueError("indicator_history_identity_unavailable")
    return ({
        "schema": "guanlan.csi-indicator-history-audit.v1",
        "status": "candidate_only", "formalValuation": False,
        "identityCount": len(observations),
        "totalDailyObservations": sum(row["recordCount"] for row in reports
                                      if "recordCount" in row),
        "totalConflictDays": sum(row.get("conflictDays", 0) for row in reports),
        "reports": reports,
    }, observations)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, default=ARCHIVE)
    parser.add_argument("--routes", type=Path, default=ROUTES)
    parser.add_argument("--db", type=Path)
    parser.add_argument("--code")
    parser.add_argument("--include-observations", action="store_true")
    args = parser.parse_args()
    report, observations = audit_archive(
        args.archive, args.routes, date.today(), args.db,
        args.code.strip().upper() if args.code else None,
    )
    if args.include_observations:
        report["observations"] = observations
    print(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
