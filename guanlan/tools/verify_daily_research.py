"""Read-only real-data consistency audit; never synthesizes financial values."""
from __future__ import annotations
import hashlib
import json
from pathlib import Path
import random
import sqlite3
import sys
import threading
import urllib.request
from http.server import ThreadingHTTPServer

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from daily_valuation.cli import query, read_connection, handler
from daily_valuation.service import DEFAULT_DB


def main():
    rng = random.Random(20260830)  # Selection only, never financial data generation.
    codes = rng.sample(["000300.CSI", "000905.CSI", "000922.CSI", "H30269.CSI", "399971.SZ"], 3)
    report = []
    db = read_connection(DEFAULT_DB)
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler(DEFAULT_DB))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        for code in codes:
            response = query(DEFAULT_DB, code, {"range": "1y"})
            with opener.open(f"http://127.0.0.1:{server.server_port}/api/indexes/{code}/valuation/history?range=1y", timeout=15) as reply:
                http_response = json.load(reply)
            points = response["items"]
            selected = rng.sample(points, min(10, len(points)))
            checks = []
            for item in selected:
                day = item["tradeDate"].replace("-", "")
                rows = db.execute("SELECT close FROM index_daily WHERE code=? AND trade_date=?", (code, day)).fetchall()
                matches = len(rows) == 1 and float(rows[0][0]) == item["closePrice"]
                checks.append({"tradeDate": item["tradeDate"], "databaseApiEqual": matches,
                               "valuationAvailable": item["compositePercentile"] is not None})
            days = [p["tradeDate"] for p in points]
            report.append({"indexCode": code, "dailyRows": len(points), "httpApiEqual": response == http_response,
                           "ascendingUniqueDates": days == sorted(set(days)),
                           "checkedRows": checks, "coverage": response["dataCompleteness"],
                           "payloadSha256": hashlib.sha256(json.dumps(response, sort_keys=True, ensure_ascii=False).encode()).hexdigest(),
                           "uiVerification": "requires_native_runtime_check"})
    finally:
        db.close()
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
    sys.stdout.reconfigure(encoding="utf-8")
    print(json.dumps({"readOnly": True, "indices": report}, ensure_ascii=False, indent=2))
    return 0 if all(r["httpApiEqual"] and len(r["checkedRows"]) == 10 and all(c["databaseApiEqual"] for c in r["checkedRows"]) for r in report) else 1


if __name__ == "__main__":
    raise SystemExit(main())
