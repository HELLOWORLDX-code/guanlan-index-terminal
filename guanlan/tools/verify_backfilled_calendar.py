"""Read-only verification of real calendar receipts and retained price coverage."""
import hashlib
import json
from datetime import date
from pathlib import Path
import sqlite3
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from daily_valuation.service import DEFAULT_DB, read_rows, completeness

with sqlite3.connect(DEFAULT_DB.as_uri()+"?mode=ro", uri=True) as db:
    db.execute("PRAGMA query_only=ON")
    receipt_count = 0
    for digest,payload in db.execute("SELECT digest,payload FROM daily_research_calendar_receipt"):
        assert hashlib.sha256(payload.encode()).hexdigest() == digest
        body = json.loads(payload)
        for day,opened in body["rows"]:
            stored = db.execute("SELECT is_open FROM daily_research_calendar WHERE exchange=? AND calendar_date=?", (body["exchange"],day)).fetchone()
            assert stored and stored[0] == opened
        receipt_count += 1
    print(json.dumps({"calendar":db.execute("SELECT count(*),min(calendar_date),max(calendar_date),sum(is_open) FROM daily_research_calendar").fetchone(),"verified_receipts":receipt_count}))
    for code in ("000300.CSI","000905.CSI","H30269.CSI"):
        rows = read_rows(db, code)
        coverage = completeness(db, rows, rows[0]["trade_date"], date.today().isoformat())
        print(json.dumps({"code": code, "expected": coverage["expectedTradingDays"],
            "observed": coverage["actualTradingDays"], "missing": coverage["missingDates"],
            "historical_missing": coverage["historicalMissingDates"],
            "pending_current": coverage["pendingCurrentDates"],
            "unexpected": coverage["unexpectedDates"],
            "calendar_status": coverage["calendarStatus"],
            "notice": coverage["observationNotice"]}, ensure_ascii=False))
