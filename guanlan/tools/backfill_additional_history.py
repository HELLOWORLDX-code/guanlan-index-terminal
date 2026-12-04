"""One-off bounded, explicitly authorized history job; not a scheduled task."""
from datetime import date
import argparse
import hashlib
import json
import sqlite3
from daily_valuation.service import DEFAULT_DB
from daily_valuation import metric_history_backfill as metrics
from daily_valuation import price_history_snapshot as prices

CODES = ('000001.SH','399001.SZ','399005.SZ')

def fingerprint(db):
    records=[]
    for table in ('index_daily','index_metrics_daily'):
        for code in CODES:
            records.extend((table,list(r)) for r in db.execute(f'SELECT * FROM {table} WHERE code=? ORDER BY trade_date',(code,)))
    return hashlib.sha256(json.dumps(records,ensure_ascii=True,sort_keys=True).encode()).hexdigest()

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--execute-personal-history',action='store_true')
    args=parser.parse_args()
    if not args.execute_personal_history:
        parser.error('explicit --execute-personal-history is required; no network or database write performed')
    with sqlite3.connect(DEFAULT_DB,timeout=20) as db:
        before=fingerprint(db)
        print(json.dumps({'legacy_before':before}),flush=True)
        for code in CODES:
            limits=db.execute('SELECT min(trade_date),max(trade_date) FROM index_daily WHERE code=?',(code,)).fetchone()
            def parsed(value):
                return date.fromisoformat(value if '-' in value else value[:4]+'-'+value[4:6]+'-'+value[6:])
            first=parsed(limits[0]); last=parsed(limits[1])
            first=max(first,date(2004,1,1))
            for year in range(first.year,last.year+1):
                start=max(first,date(year,1,1));end=min(last,date(year,12,31))
                result=metrics.save(db,metrics.fetch(code,start,end,authorized=True),code,start,end)
                price_rows,evidence=prices.fetch(code,start,end,authorized=True)
                proof=prices.save(db,price_rows,code,start,end,evidence)
                counts={key:len(value) if isinstance(value,list) else value for key,value in proof.items()}
                print(json.dumps({'code':code,'year':year,'metrics':result,'price':counts}),flush=True)
                if proof.get('conflicting_close_days'):
                    raise RuntimeError('retained_price_conflict_review_required')
        after=fingerprint(db)
        print(json.dumps({'legacy_after':after,'unchanged':before==after}),flush=True)
        if before!=after: raise RuntimeError('legacy_changed')

if __name__=='__main__': main()
