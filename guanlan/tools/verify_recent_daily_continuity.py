"""Read-only recent calendar/DB/chart parity across all admitted history indices.

Fails on a missing trading day rather than counting the returned rows as full
coverage. Source values, prices, tooltip fields and bands must share each date.
"""
from datetime import date
import json
import math
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from daily_valuation.service import DEFAULT_DB, read_rows
from daily_valuation.engine import iso_date
from daily_valuation.chart import chart
from daily_valuation.metric_history_backfill import ROUTES, read_snapshots
from daily_valuation.price_history_snapshot import calendar_days
from tools.verify_current_bands import verify

def verify_percentiles(items, raw, metric, *, allow_missing=False, reference_raw=None):
    """Independent ECDF check for this audit's positive, same-source ALL window.

    Deliberately uses counting, not the production sorted-window algorithm.
    Not a PIT verifier: present-day source snapshots cannot establish PIT.
    """
    if [r['tradeDate'] for r in items] != [r['trade_date'] for r in raw]:
        raise AssertionError('percentile_date_parity')
    values = [r.get(metric) for r in raw]
    reference_values = [r.get(metric) for r in (reference_raw if reference_raw is not None else raw)]
    # Full histories can contain explicit null metrics before coverage begins.
    # Keep those dates and verify null outputs, never rank them as zero.
    sample = [v for v in reference_values if v is not None] if allow_missing else reference_values
    if len(sample) < 60 or any(isinstance(v, bool) or not isinstance(v, (int, float))
                               or not math.isfinite(v) or v <= 0 for v in sample):
        raise AssertionError('percentile_audit_sample_invalid')
    for item, value in zip(items, values):
        if allow_missing and value is None:
            if item.get('percentile') is not None or item.get('percentiles', {}).get(metric) is not None:
                raise AssertionError('missing_metric_ranked')
            continue
        expected = sum(v <= value for v in sample) * 100 / len(sample)
        # Check both the selected series and the multi-indicator tooltip series.
        for actual in (item.get('percentile'), item.get('percentiles', {}).get(metric)):
            if isinstance(actual, bool) or not isinstance(actual, (float, int)) \
                    or not math.isfinite(actual) or not 0 <= actual <= 100 \
                    or not math.isclose(actual, expected, rel_tol=1e-12, abs_tol=1e-10):
                raise AssertionError('percentile_formula_mismatch')
    return len(items) * 2

def audit(db, start, end):
    expected={iso_date(day) for day in calendar_days(db,start,end)}
    results=[]
    for code in ROUTES:
        all_raw=[r for r in read_rows(db,code) if r['trade_date']<=str(end)]
        raw=[r for r in all_raw if str(start)<=r['trade_date']]
        if {r['trade_date'] for r in raw} != expected or len(raw)!=len(expected):
            raise AssertionError(code+': recent_price_calendar_gap_or_duplicate')
        sources=read_snapshots(db,code)
        for row in raw:
            day=row['trade_date']
            if day not in sources: raise AssertionError(code+': missing_metric_source')
            for metric in ('pe_ttm','pb'):
                if row[metric] != sources[day][metric]:
                    raise AssertionError(code+': source_raw_metric_mismatch')
            stored=db.execute('SELECT close FROM index_daily WHERE code=? AND (trade_date=? OR trade_date=?)',
                              (code,day,day.replace('-',''))).fetchall()
            if len(stored)!=1 or stored[0][0]!=row['close_price']:
                raise AssertionError(code+': raw_price_mismatch')
        for metric,field in [('pe_ttm','peTtm'),('pb','pb')]:
            response=chart(db,code,{'metric':metric,'chartMode':'valuation_band','startDate':str(start),
                                  'endDate':str(end),'calculationMode':'current','percentilePeriod':'all'})
            for item,row in zip(response['items'],raw):
                if item[field]!=row[metric] or item['metricValue']!=row[metric] or item['closePrice']!=row['close_price']:
                    raise AssertionError(code+': chart_readout_mismatch')
            rank_checks = verify_percentiles(response['items'], raw, metric,
                                             allow_missing=True, reference_raw=all_raw)
            results.append({'code':code,'metric':metric,'percentileChecks':rank_checks,
                            **verify(response['items'],raw,metric,reference_raw=all_raw)})
    return results

if __name__=='__main__':
    import argparse
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--start',type=date.fromisoformat,required=True)
    parser.add_argument('--end',type=date.fromisoformat,required=True)
    args=parser.parse_args()
    if args.start>args.end or args.end>=date.today(): parser.error('completed historical interval required')
    with sqlite3.connect(DEFAULT_DB.as_uri()+'?mode=ro',uri=True) as db:
        db.execute('PRAGMA query_only=ON');db.execute('BEGIN')
        print(json.dumps(audit(db,args.start,args.end),ensure_ascii=True,indent=2))
