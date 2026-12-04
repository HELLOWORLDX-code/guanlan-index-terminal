"""Read-only full-history performance and daily-identity acceptance.

Measures real local responses without sampling, source calls, cache mutation or
database writes. Timing is evidence for this machine, not a universal SLA.
"""
from __future__ import annotations

import json
import statistics
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from daily_valuation.chart import chart
from daily_valuation.cli import read_connection
from daily_valuation.service import DEFAULT_DB
from tools.verify_seven_index_daily_chart import AUDITED_INDEX_CODES

INDEX_CODES = AUDITED_INDEX_CODES
MODES = ("percentile", "valuation_band", "price_state", "comparison")


def run() -> dict[str, object]:
    db = read_connection(DEFAULT_DB)
    try:
        db.execute("BEGIN")
        results = []
        for code in INDEX_CODES:
            expected_dates = None
            mode_results = []
            for mode in MODES:
                started = time.perf_counter()
                response = chart(db, code, {
                    "metric": "pe_ttm", "chartMode": mode,
                    "calculationMode": "current", "percentilePeriod": "all",
                    "frequency": "daily",
                    "includeBands": mode == "valuation_band",
                    "includeSegments": mode != "raw",
                })
                elapsed_ms = (time.perf_counter() - started) * 1000
                dates = [item["tradeDate"] for item in response["items"]]
                assert dates == sorted(set(dates))
                # ChiNext launched later than the other admitted histories; use
                # a real multi-year daily threshold, never synthetic padding.
                assert len(dates) >= 3000
                if expected_dates is None:
                    expected_dates = dates
                else:
                    assert dates == expected_dates, (code, mode, "daily_identity_changed")
                encoded_bytes = len(json.dumps(response, ensure_ascii=False,
                    separators=(",", ":")).encode("utf-8"))
                mode_results.append({
                    "mode": mode, "dailyRows": len(dates),
                    "elapsedMs": round(elapsed_ms, 1),
                    "responseMiB": round(encoded_bytes / 1024 / 1024, 2),
                })
            results.append({
                "indexCode": code,
                "dailyRowsRetainedInEveryMode": len(expected_dates or []),
                "medianModeMs": round(statistics.median(
                    item["elapsedMs"] for item in mode_results), 1),
                "modes": mode_results,
            })
        assert db.total_changes == 0
        return {
            "scope": "real local full daily rows; no visual sampling; read-only",
            "indices": results,
            "databaseWrites": db.total_changes,
        }
    finally:
        db.close()


if __name__ == "__main__":
    print(json.dumps(run(), ensure_ascii=False, indent=2))
