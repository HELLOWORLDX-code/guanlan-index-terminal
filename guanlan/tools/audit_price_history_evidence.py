"""Read-only inventory of retained price evidence; never promotes rows or fetches data.

Envelope matching is necessary but not sufficient for acceptance: normalized
payload digests and value parity must also be independently verified on import.
Annual windows are a research recheck plan, not authorization or scheduled work.
"""
from collections import Counter
from datetime import date
import hashlib
import json
import sqlite3
from daily_valuation.engine import iso_date
from daily_valuation.service import DEFAULT_DB

ROUTES = {'000300.CSI':'000300.SH','000905.CSI':'000905.SH',
          '000016.SH':'000016.SH','399006.SZ':'399006.SZ'}


def matches(price, receipt, code):
    """Require same index, day, source, variant, batch, licence and price field."""
    if code not in ROUTES or not price.get('receipt_digest') or not price.get('batch_id'):
        return False
    try:
        day=iso_date(price['trade_date'])
        identities = price['canonical_code'] == code == receipt['canonical_code'] == receipt['code']
        identities &= price['provider_code'] == receipt['provider_code'] == ROUTES[code]
        days = all(iso_date(receipt[k]) == day for k in ('trade_date','target_trade_date','actual_data_date'))
        fields=json.loads(receipt['returned_fields'])
        units=json.loads(receipt['units'])
        return bool(identities and days and price['quality_status'] == receipt['status'] == 'accepted'
            and price['variant'] == receipt['variant'] == 'PR'
            and price['source'] == receipt['source'] == 'Tushare'
            and price['receipt_digest'] == receipt['response_digest']
            and price['batch_id'] == receipt['batch_id']
            and receipt['license_status'] == 'tushare_entitled'
            and receipt['api_or_file'] == 'index_daily'
            and isinstance(fields,list) and 'close' in fields and units.get('close') == 'index_points')
    except (KeyError, TypeError, ValueError, AttributeError):
        return False


def inventory(prices, receipts, code):
    by_digest={}
    for r in receipts:
        by_digest.setdefault(r.get('response_digest'),[]).append(r)
    counts=Counter(); years={}; dates=set()
    for p in prices:
        day=iso_date(p['trade_date'])
        if day in dates: raise ValueError('duplicate_price_date')
        dates.add(day)
        candidates=by_digest.get(p.get('receipt_digest'),[]) if p.get('receipt_digest') else []
        if any(matches(p,r,code) for r in candidates):
            counts['linkedEnvelopeDays']+=1
            continue
        state='missingReceiptDays' if not p.get('receipt_digest') else 'unmatchedEnvelopeDays'
        counts[state]+=1
        year=years.setdefault(day[:4],[]); year.append(day)
    return {'code':code,'retainedDays':len(prices),
            **{k:counts[k] for k in ('linkedEnvelopeDays','missingReceiptDays','unmatchedEnvelopeDays')},
            'recheckWindows':[{'startDate':min(v),'endDate':max(v),'retainedDaysToCompare':len(v)}
                              for _,v in sorted(years.items())],
            'acceptance':'inventory_only_not_price_verification'}


def audit(db):
    db.row_factory=sqlite3.Row
    results=[]; digest=hashlib.sha256()
    for code in ROUTES:
        prices=[dict(r) for r in db.execute('SELECT * FROM index_daily WHERE code=? ORDER BY trade_date',(code,))]
        receipts=[dict(r) for r in db.execute('SELECT * FROM source_receipt WHERE code=? OR canonical_code=?',(code,code))]
        for p in prices: digest.update(json.dumps(p,sort_keys=True,ensure_ascii=True).encode())
        results.append(inventory(prices,receipts,code))
    return {'readOnly':True,'priceRowsSha256':digest.hexdigest(),'indices':results,
            'nextAction':'Recheck historical price snapshots against retained values; preserve original rows; no PIT promotion.'}


if __name__ == '__main__':
    with sqlite3.connect(DEFAULT_DB.as_uri()+'?mode=ro',uri=True) as db:
        db.execute('PRAGMA query_only=ON'); db.execute('BEGIN')
        print(json.dumps(audit(db),ensure_ascii=True,indent=2))
