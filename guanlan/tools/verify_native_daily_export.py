"""Read-only DB -> chart -> actual C# reader/exporter -> Python CSV roundtrip.

No network or UI; the test harness must already be built. CSV travels in pipes.
"""
import csv
import io
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from daily_valuation.chart import chart
from daily_valuation.service import DEFAULT_DB, read_rows
from daily_valuation.metric_history_backfill import read_snapshots

HARNESS = ROOT.parent / '商业版终端/desktop/GuanlanDesktop/tests/ChartExport.SelfTest/bin/Release/net10.0/ChartExport.SelfTest.dll'
DOTNET = Path(os.environ.get('ProgramFiles', 'C:/Program Files')) / 'dotnet/dotnet.exe'
CODES = ('000300.CSI', '000905.CSI', '000016.SH', '399006.SZ', '000001.SH', '399001.SZ', '399005.SZ')
NUMBERS = ('closePrice', 'peTtm', 'peLyr', 'pb', 'psTtm', 'dividendYield', 'metricValue',
           'metricRawValue', 'percentile', 'compositePercentile', 'statePercentile', 'weightCoverage')
CONTEXT = ('indexCode', 'indexName', 'metric', 'chartMode', 'percentilePeriod', 'calculationMode',
           'startDate', 'endDate', 'configDigest', 'calculatedAt')


def verify_csv(text, response, expected):
    exported = list(csv.DictReader(io.StringIO(text)))
    if len(exported) != len(expected):
        raise AssertionError('export_row_count_mismatch')
    checked = 0
    for original, row in zip(expected, exported):
        if row['tradeDate'] != original['tradeDate']:
            raise AssertionError('export_date_mismatch')
        for key in CONTEXT:
            if row[key] != str(response.get(key) or ''):
                raise AssertionError('export_context_mismatch:' + key)
        values = {k: original.get(k) for k in NUMBERS}
        values.update({k + '_expensivePercentile': original['percentiles'].get(k)
                       for k in ('pe_ttm', 'pe_lyr', 'pb', 'ps_ttm', 'dividend_yield')})
        values.update({'band_' + k: original['bands'].get(k) for k in ('q10', 'q30', 'q50', 'q70', 'q90')})
        for key, value in values.items():
            if (value is None and row[key] != '') or (value is not None and (row[key] == '' or float(row[key]) != value)):
                raise AssertionError('export_number_or_null_mismatch:' + key)
            checked += 1
    return checked


def audit(db, codes=CODES):
    if not HARNESS.is_file():
        raise RuntimeError('build_ChartExport_SelfTest_first')
    env = {k: v for k, v in os.environ.items()
           if not any(word in k.upper() for word in ('TOKEN', 'PROXY', 'SECRET', 'PASSWORD'))}
    report = []
    for code in codes:
        raw = read_rows(db, code)
        snapshots = read_snapshots(db, code)
        prices = {f'{d[:4]}-{d[4:6]}-{d[6:]}': v for d, v in db.execute(
            'SELECT trade_date,close FROM index_daily WHERE code=?', (code,))}
        for perspective in ('current', 'point_in_time'):
            for metric in ('pe_ttm', 'pb'):
                response = chart(db, code, {'metric': metric, 'chartMode': 'valuation_band',
                    'range': 'all', 'calculationMode': perspective, 'percentilePeriod': 'all',
                    'compact': 'true'})
                items = response['items']
                if [r['tradeDate'] for r in items] != [r['trade_date'] for r in raw]:
                    raise AssertionError('original_daily_dates_changed')
                for item in items:
                    if item['closePrice'] != prices[item['tradeDate']]:
                        raise AssertionError('original_database_price_mismatch')
                    source = snapshots.get(item['tradeDate'])
                    if source:
                        for field, name in (('pe_ttm', 'peTtm'), ('pb', 'pb')):
                            if source.get(field) != item[name]:
                                raise AssertionError('source_metric_mismatch')
                n = len(items)
                for left, right in ((0, n-1), (n//3, 2*n//3), (n-1, n-1)):
                    result = subprocess.run([str(DOTNET), str(HARNESS), '--stdin-csv'],
                        input=json.dumps({'response': response, 'left': left, 'right': right}),
                        text=True, encoding='utf-8', capture_output=True, timeout=60, env=env,
                        creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0)
                    if result.returncode:
                        raise AssertionError('native_export_failed:' + result.stderr[-1000:])
                    checks = verify_csv(result.stdout, response, items[left:right+1])
                    report.append({'code': code, 'metric': metric, 'perspective': perspective,
                                   'rows': right-left+1, 'numericAndNullChecks': checks})
        print(json.dumps({'verifiedIndex': code, 'cases': 12}), flush=True)
    return report


if __name__ == '__main__':
    with sqlite3.connect(DEFAULT_DB.as_uri() + '?mode=ro', uri=True) as db:
        db.execute('PRAGMA query_only=ON')
        db.execute('BEGIN')
        report = audit(db)
    print(json.dumps({'scope': 'database_chart_native_reader_csv', 'nativeUiVerified': False,
        'indices': len(CODES), 'cases': len(report), 'exportedRowsChecked': sum(r['rows'] for r in report),
        'numericAndNullChecks': sum(r['numericAndNullChecks'] for r in report)}))
