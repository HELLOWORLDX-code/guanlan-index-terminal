"""Read-only proof that native compact payload preserves every daily chart fact."""
from __future__ import annotations

import json
from pathlib import Path
import sqlite3
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from daily_valuation.chart import chart
from daily_valuation.service import DEFAULT_DB

CODES = ("000300.CSI", "000905.CSI", "000016.SH", "399006.SZ",
         "000001.SH", "399001.SZ", "399005.SZ")
PARITY = ("tradeDate", "closePrice", "peTtm", "peLyr", "pb", "psTtm",
          "dividendYield", "metricValue", "percentile", "percentiles",
          "sampleCounts", "bands", "valuationLevel", "dataSource", "sourceDate",
          "updatedAt", "dataStatus", "missingReason", "calculationReason")


def verify(database: Path = DEFAULT_DB) -> dict[str, object]:
    report = []
    connection = sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True)
    try:
        connection.execute("PRAGMA query_only=ON")
        for code in CODES:
            params = {"metric": "pb", "chartMode": "valuation_band", "range": "all",
                      "percentilePeriod": "all", "calculationMode": "current",
                      "includeBands": "true", "includeSegments": "true"}
            full = chart(connection, code, params)
            compact = chart(connection, code, {**params, "compact": "true"})
            if len(full["items"]) != len(compact["items"]):
                raise AssertionError("compact_daily_row_count_mismatch")
            for original, reduced in zip(full["items"], compact["items"]):
                if any(original.get(key) != reduced.get(key) for key in PARITY):
                    raise AssertionError("compact_daily_fact_mismatch")
            full_bytes = len(json.dumps(full, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
            compact_bytes = len(json.dumps(compact, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
            if compact_bytes >= full_bytes:
                raise AssertionError("compact_payload_not_smaller")
            report.append({"indexCode": code, "dailyRows": len(compact["items"]),
                           "fullMiB": round(full_bytes / 1048576, 2),
                           "compactMiB": round(compact_bytes / 1048576, 2),
                           "reductionPercent": round((1 - compact_bytes / full_bytes) * 100, 1)})
    finally:
        connection.close()
    return {"indices": report, "databaseWrites": 0, "allDailyFactsPreserved": True}


if __name__ == "__main__":
    print(json.dumps(verify(), ensure_ascii=False, indent=2))
