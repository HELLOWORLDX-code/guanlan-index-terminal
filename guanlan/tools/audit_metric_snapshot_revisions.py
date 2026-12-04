"""Audit whether repeated historical metric snapshots revise prior values."""
from __future__ import annotations

import argparse
import hashlib
import json
import sqlite3
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from daily_valuation.metric_history_backfill import FIELDS, ROUTES, validate
from daily_valuation.service import DEFAULT_DB


def audit(records: list[tuple[str, str, str, str, str, str, str]], code: str) -> dict[str, object]:
    if code not in ROUTES:
        raise ValueError("revision_audit_identity_invalid")
    ranges: dict[tuple[str, str], int] = defaultdict(int)
    observations: dict[tuple[str, str], set[float | None]] = defaultdict(set)
    verified = 0
    fetched = []
    for digest, canonical, start, end, payload, fetched_at, source in records:
        if canonical != code or source != "Tushare/index_dailybasic" or hashlib.sha256(payload.encode()).hexdigest() != digest:
            raise ValueError("revision_audit_snapshot_invalid")
        body = json.loads(payload)
        if (body.get("canonical_code") != code or body.get("provider_code") != ROUTES[code]
                or body.get("api") != "index_dailybasic" or body.get("basis") != "source_snapshot_not_pit"):
            raise ValueError("revision_audit_envelope_invalid")
        from datetime import date
        rows = validate(body.get("rows", []), code, date.fromisoformat(start), date.fromisoformat(end))
        ranges[(start, end)] += 1
        fetched.append(fetched_at)
        verified += 1
        for row in rows:
            for field in ("pe", "pe_ttm", "pb"):
                observations[(row["trade_date"], field)].add(row[field])
    revised = [{"tradeDate": day, "metric": metric, "versionCount": len(values)}
               for (day, metric), values in observations.items() if len(values) > 1]
    return {
        "schema": "guanlan.metric-snapshot-revision-audit.v1", "indexCode": code,
        "verifiedSnapshotCount": verified, "rangeCount": len(ranges),
        "duplicateRangeCount": sum(count > 1 for count in ranges.values()),
        "maxVersionsPerRange": max(ranges.values(), default=0),
        "observedDateMetricCount": len(observations), "revisedDateMetricCount": len(revised),
        "revisionSamples": sorted(revised, key=lambda item: (item["tradeDate"], item["metric"]))[:50],
        "firstFetchedAt": min(fetched, default=None), "lastFetchedAt": max(fetched, default=None),
        "pitEvidence": "insufficient" if not ranges or max(ranges.values()) < 2 else "revision_stability_observed",
        "formalValuation": "disabled",
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--code", default="000300.CSI", choices=ROUTES)
    parser.add_argument("--database", type=Path, default=DEFAULT_DB)
    args = parser.parse_args()
    with sqlite3.connect(args.database.as_uri() + "?mode=ro", uri=True) as db:
        db.execute("PRAGMA query_only=ON")
        has_receipts = db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='daily_research_metric_fetch_receipt'").fetchone()
        if has_receipts:
            records = db.execute(
                "SELECT s.digest,r.canonical_code,r.start_date,r.end_date,s.payload,r.fetched_at,r.source "
                "FROM daily_research_metric_fetch_receipt r JOIN daily_research_metric_snapshot s ON s.digest=r.digest "
                "WHERE r.canonical_code=? ORDER BY r.start_date,r.fetched_at", (args.code,)).fetchall()
        else:
            records = db.execute(
                "SELECT digest,canonical_code,start_date,end_date,payload,fetched_at,source "
                "FROM daily_research_metric_snapshot WHERE canonical_code=? ORDER BY start_date,fetched_at",
                (args.code,)).fetchall()
    print(json.dumps(audit(records, args.code), ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
