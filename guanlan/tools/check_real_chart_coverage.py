"""Read-only real-index coverage and raw-series parity audit; no network."""
import json
import math
import random
import sqlite3
import sys
from contextlib import closing

sys.path.insert(0, r'E:\观澜指数估值软件\guanlan')
from daily_valuation.service import DEFAULT_DB, read_rows
from daily_valuation.metric_history_backfill import ROUTES, read_snapshots
from daily_valuation.chart import chart


CHART_CASES = (
    ('percentile', 'pe_ttm'),
    ('valuation_band', 'pe_ttm'),
    ('price_state', 'pe_ttm'),
    ('comparison', 'composite'),
)


def verify_chart_modes(db, code, latest_snapshot_date):
    evidence = {}
    for mode, metric in CHART_CASES:
        payload = chart(db, code, {'metric': metric, 'chartMode': mode,
                                  'calculationMode': 'current', 'range': 'all',
                                  'endDate': latest_snapshot_date})
        items = payload['items']
        dates = [item['tradeDate'] for item in items]
        assert dates == sorted(dates) and len(dates) == len(set(dates)), (code, mode, 'daily_axis_invalid')
        assert payload['chartMode'] == mode and payload['metric'] == metric
        for item in items:
            for value in (item.get('percentile'), item.get('compositePercentile')):
                assert value is None or 0 <= value <= 100, (code, mode, item['tradeDate'], 'percentile_range')

        usable_field = 'statePercentile' if mode == 'price_state' else 'percentile'
        usable = sum(item.get(usable_field) is not None for item in items)
        mode_evidence = {'daily_rows': len(items), 'usable_days': usable}
        if mode == 'valuation_band':
            band_days = 0
            for item in items:
                bands = [item['bands'][key] for key in ('q10', 'q30', 'q50', 'q70', 'q90')]
                if all(value is not None for value in bands):
                    assert bands == sorted(bands) and all(math.isfinite(value) for value in bands), (
                        code, item['tradeDate'], 'band_order_invalid')
                    assert len(item['bandAreas']) == 5
                    band_days += 1
            mode_evidence['band_days'] = band_days
        elif mode == 'price_state':
            previous_end = None
            for segment in payload['valuationSegments']:
                assert segment['tradingDays'] > 0 and segment['startDate'] <= segment['endDate']
                assert previous_end is None or previous_end < segment['startDate'], (code, 'segment_overlap')
                previous_end = segment['endDate']
            mode_evidence['segments'] = len(payload['valuationSegments'])
            if not usable and items:
                mode_evidence['unavailable_reason'] = items[-1].get('calculationReason')
        elif mode == 'comparison':
            comparison_days = 0
            for item in items:
                pe = item['percentiles'].get('pe_ttm')
                pb = item['percentiles'].get('pb')
                if pe is not None and pb is not None:
                    assert 0 <= pe <= 100 and 0 <= pb <= 100
                    comparison_days += 1
            mode_evidence['pe_pb_comparison_days'] = comparison_days
        evidence[mode] = mode_evidence
    return evidence

with closing(sqlite3.connect(DEFAULT_DB.as_uri() + '?mode=ro', uri=True)) as db:
    db.execute('PRAGMA query_only=ON')
    for code in ROUTES:
        rows = read_rows(db, code, include_raw=True)
        snapshots = read_snapshots(db, code)
        assert snapshots, (code, 'no_verified_history_snapshot')
        latest_snapshot_date = max(snapshots)
        fields = {}
        for key in ('close_price','pe_source','pe_ttm','pb','pe_lyr','ps_ttm','dividend_yield'):
            available = [r for r in rows if r.get(key) is not None]
            fields[key] = {'days':len(available), 'first':available[0]['trade_date'] if available else None,
                           'last':available[-1]['trade_date'] if available else None}
        checks = 0
        for metric,source_field in (('pe_source','pe'),('pe_ttm','pe_ttm'),('pb','pb')):
            payload = chart(db, code, {'metric':metric,'chartMode':'valuation_band',
                                      'calculationMode':'current','range':'all',
                                      'endDate':latest_snapshot_date})
            candidates = [r for r in payload['items'] if r['tradeDate'] in snapshots and r['metricValue'] is not None]
            assert len(candidates) >= 20, (code, metric, 'insufficient_real_samples')
            for item in random.Random(f'{code}:{metric}:20260831').sample(candidates,20):
                expected = snapshots[item['tradeDate']][source_field]
                assert item['metricValue'] == expected, (code,metric,item['tradeDate'],'metric_mismatch')
                original = next(r for r in rows if r['trade_date'] == item['tradeDate'])
                assert item['closePrice'] == original['close_price']
                assert item['percentile'] is None or 0 <= item['percentile'] <= 100
                bands = [item['bands'][q] for q in ('q10','q30','q50','q70','q90')]
                if all(v is not None for v in bands):
                    assert all(math.isfinite(v) for v in bands) and bands == sorted(bands)
                checks += 1
            fields[metric]['chart_daily_rows'] = len(payload['items'])
            fields[metric]['chart_rank_days'] = sum(r['percentile'] is not None for r in payload['items'])
            fields[metric]['chart_band_days'] = sum(r['bands']['q50'] is not None for r in payload['items'])
            fields[metric]['latest_snapshot_date'] = latest_snapshot_date
            fields[metric]['latest_value_matches'] = payload['items'][-1]['metricValue'] == snapshots[latest_snapshot_date][source_field]
        chart_modes = verify_chart_modes(db, code, latest_snapshot_date)
        print(json.dumps({'index':code,'fields':fields,'verified_snapshot_days':len(snapshots),
                          'sample_checks_passed':checks,'read_only':True,
                          'chart_modes':chart_modes,
                          'formal_release_accepted':False,
                          'scope':'backend_only_not_rendered_UI'},ensure_ascii=False),flush=True)
