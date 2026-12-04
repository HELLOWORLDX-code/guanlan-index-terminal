"""All-route database -> actual chart-query acceptance; no financial writes.

The local report contains identities, counts, dates and missing states only.
No prices, provider payloads, account details or credentials are exported.
"""
from __future__ import annotations
import argparse
from contextlib import redirect_stdout
from datetime import datetime, timedelta, timezone
import io
import json
import math
from pathlib import Path
import sqlite3
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def verify(output: Path):
    from tools.index_update_inventory import main as inventory_main
    from daily_valuation.cli import query
    from daily_valuation.service import DEFAULT_DB
    stream = io.StringIO()
    with redirect_stdout(stream):
        status = inventory_main()
    if status != 0:
        raise ValueError('catalogue_inventory_unavailable')
    inventory = json.loads(stream.getvalue())
    codes = [r['indexCode'] for r in inventory['items']]
    if len(codes) != 299 or len(set(codes)) != 299 or any('930903' in c for c in codes):
        raise ValueError('catalogue_scope_invalid')
    today = datetime.now(timezone(timedelta(hours=8))).date().isoformat()
    db = sqlite3.connect(DEFAULT_DB.resolve().as_uri() + '?mode=ro', uri=True)
    db.execute('PRAGMA query_only=ON')
    results = []
    try:
        names = dict(db.execute('SELECT code,name FROM index_catalog'))
        for number, row in enumerate(inventory['items'], 1):
            code = row['indexCode']
            result = dict(row, indexName=names.get(code, code))
            try:
                response = query(DEFAULT_DB, code, dict(endDate=today, range='all',
                    percentilePeriod='all', perspective='current', calculationMode='current',
                    metric='close', chartMode='raw', includeBands='false', includeSegments='false', compact='true'), True)
                items = response['items']
                actual = {r['tradeDate']: r.get('closePrice') for r in items}
                stored = {str(day)[:4]+'-'+str(day)[4:6]+'-'+str(day)[6:8]: value
                          for day, value in db.execute('SELECT trade_date,close FROM index_daily WHERE code=? ORDER BY trade_date', (code,))}
                stored = {day: value for day, value in stored.items() if day <= today}
                if response.get('frequency') != 'daily' or len(actual) != len(items) or list(actual) != sorted(actual):
                    raise ValueError('daily_dates_invalid')
                if set(actual) != set(stored):
                    raise ValueError('daily_dates_differ_from_database')
                for day, value in actual.items():
                    if value is None or not math.isfinite(value) or value != stored[day]:
                        raise ValueError('daily_point_differs_from_database')
                fields = {}
                for field in ('peTtm', 'pb', 'psTtm', 'dividendYield'):
                    dates = [r['tradeDate'] for r in items if r.get(field) is not None]
                    if dates:
                        fields[field] = dict(days=len(dates), first=dates[0], last=dates[-1])
                result['chartAcceptance'] = dict(status='verified' if items else 'empty_source',
                    dailyPointCount=len(items), firstDate=min(actual) if actual else None,
                    lastDate=max(actual) if actual else None, availableFields=fields)
            except (ValueError, OSError, sqlite3.Error, KeyError, TypeError):
                result['chartAcceptance'] = dict(status='failed', errorCode='daily_surface_verification_failed')
            results.append(result)
            if number % 25 == 0:
                print(json.dumps(dict(checked=number, total=len(codes)), ensure_ascii=False), flush=True)
    finally:
        db.close()
    excluded = dict(indexCode='930903.CSI', indexName=names.get('930903.CSI', '禁配目录项'), status='identity_excluded')
    report = dict(schema='guanlan.catalogue-delivery-audit.v1', generatedAt=datetime.now(timezone.utc).isoformat(),
        readonly=True, databaseFinancialWrites=0, declaredCatalogueCount=300,
        checkedRouteCount=299, inventoryCounts=inventory['counts'],
        chartVerified=sum(r['chartAcceptance']['status']=='verified' for r in results),
        chartEmpty=sum(r['chartAcceptance']['status']=='empty_source' for r in results),
        chartFailed=sum(r['chartAcceptance']['status']=='failed' for r in results),
        dailyValuationComplete=False, items=results, excluded=[excluded])
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    summary = {k: v for k, v in report.items() if k not in {'items', 'excluded'}}
    print(json.dumps(summary, ensure_ascii=False), flush=True)
    return 0 if report['chartFailed'] == 0 else 1


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    raise SystemExit(verify(args.output.resolve()))
