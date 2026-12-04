"""Read-only full legacy comparison and actual daily API sample verification."""
import json
import random
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from daily_valuation.service import DEFAULT_DB,read_rows
from daily_valuation.metric_history_backfill import read_snapshots
from daily_valuation.cli import query

with sqlite3.connect(DEFAULT_DB.as_uri()+"?mode=ro",uri=True) as db:
    db.execute("PRAGMA query_only=ON")
    for code in ("000300.CSI","000905.CSI"):
        snapshots=read_snapshots(db,code)
        exact,diffs=0,[]
        for metric,day,value in db.execute("SELECT metric,trade_date,value FROM index_metrics_daily WHERE code=? AND coalesce(receipt_digest,'')=''",(code,)):
            iso=day[:4]+"-"+day[4:6]+"-"+day[6:]
            source=snapshots.get(iso,{}).get({"PE":"pe","PB":"pb"}[metric])
            if value==source:
                exact+=1
            else:
                diffs.append({"date":iso,"metric":metric,"old":value,"source":source})
        rows=read_rows(db,code)
        counts={key:sum(r[key] is not None for r in rows) for key in ("pb","pe_ttm")}
        checked=0
        for metric in ("pb","pe_ttm"):
            response=query(DEFAULT_DB,code,{"metric":metric,"chartMode":"raw","percentilePeriod":"10y","calculationMode":"point_in_time"},True)
            items={r["tradeDate"]:r for r in response["items"]}
            days=sorted(d for d in snapshots if d in items and snapshots[d][metric] is not None and snapshots[d][metric]>0)
            for day in random.Random(20260830).sample(days,20):
                assert items[day]["metricValue"]==snapshots[day][metric],(code,metric,day)
                assert items[day]["percentile"] is None
                checked+=1
        print(json.dumps({"code":code,"source_days":len(snapshots),"first":min(snapshots),"last":max(snapshots),"legacy_exact":exact,"legacy_differences":diffs,"reader_available":counts,"daily_api_checks":checked},ensure_ascii=True),flush=True)
