"""Read-only real chart -> production C# band reader/segmentation parity."""
import json
import math
import os
from pathlib import Path
import sqlite3
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from tools.verify_native_daily_export import CODES, DOTNET, ROOT
from daily_valuation.chart import chart
from daily_valuation.service import DEFAULT_DB

HARNESS = ROOT.parent / '商业版终端/desktop/GuanlanDesktop/tests/StateRuns.SelfTest/bin/Release/net10.0/StateRuns.SelfTest.dll'
KEYS = ('q10', 'q30', 'q50', 'q70', 'q90')


def verify(response, native):
    items = response['items']
    dates = [r['tradeDate'] for r in items]
    if native['dates'] != dates:
        raise AssertionError('native_dates_changed')
    expected = []
    for row in items:
        bands = row.get('bands') or {}
        values = [bands.get(k) for k in KEYS]
        valid = all(isinstance(v, (int, float)) and not isinstance(v, bool)
                    and math.isfinite(v) and v > 0 for v in values)
        valid = valid and all(a <= b for a, b in zip(values, values[1:]))
        expected.append(values if valid else [None]*5)
    if native['boundaries'] != expected:
        raise AssertionError('native_band_values_or_nulls_changed')
    coverage = response.get('dataCompleteness') or {}
    missing = coverage.get('historicalMissingDates', []) if coverage.get('calendarStatus') == 'normal' else []
    breaks = [i for i in range(1, len(dates)) if any(dates[i-1] < d < dates[i] for d in missing)]
    if native['breaks'] != breaks:
        raise AssertionError('native_calendar_breaks_changed')
    # Independent per-edge oracle: every adjacent valid daily edge is represented,
    # no missing day is bridged, and singleton days have no invented area width.
    edges = [(i-1, i) for i in range(1, len(items))
             if expected[i-1][0] is not None and expected[i][0] is not None and i not in breaks]
    actual = []
    for run in native['runs']:
        if len(run) < 2 or run != list(range(run[0], run[-1]+1)):
            raise AssertionError('native_run_not_daily')
        actual.extend(zip(run, run[1:]))
    if actual != edges:
        raise AssertionError('native_daily_edges_changed')
    return {'rows': len(items), 'validBandDays': sum(v[0] is not None for v in expected),
            'edges': len(edges), 'runs': len(native['runs'])}


def audit(db):
    env = {k:v for k,v in os.environ.items() if not any(s in k.upper() for s in ('TOKEN','PROXY','SECRET','PASSWORD'))}
    results = []
    for code in CODES:
        for metric in ('pe_ttm', 'pb'):
            for perspective in ('current', 'point_in_time'):
                response = chart(db, code, {'metric':metric, 'chartMode':'valuation_band',
                    'range':'all', 'percentilePeriod':'all', 'calculationMode':perspective,
                    'compact':'true'})
                result = subprocess.run([str(DOTNET), str(HARNESS), '--stdin-bands'],
                    input=json.dumps(response), text=True, encoding='utf-8', capture_output=True,
                    timeout=60, env=env, creationflags=subprocess.CREATE_NO_WINDOW if os.name=='nt' else 0)
                if result.returncode:
                    raise AssertionError('native_band_harness_failed')
                checked = verify(response, json.loads(result.stdout))
                checked.update(code=code, metric=metric, perspective=perspective)
                results.append(checked)
        print(json.dumps({'verifiedIndex':code,'cases':4}), flush=True)
    return results


if __name__ == '__main__':
    with sqlite3.connect(DEFAULT_DB.as_uri()+'?mode=ro', uri=True) as db:
        db.execute('PRAGMA query_only=ON')
        db.execute('BEGIN')
        results = audit(db)
    print(json.dumps({'cases':len(results), 'rows':sum(r['rows'] for r in results),
        'validBandDays':sum(r['validBandDays'] for r in results),
        'dailyEdges':sum(r['edges'] for r in results), 'runs':sum(r['runs'] for r in results),
        'nativeUiVerified':False}))
