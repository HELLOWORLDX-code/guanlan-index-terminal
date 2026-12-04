"""Read-only source/database/chart verification; never claims native UI or PIT acceptance.

Run from the project root: python -m tools.verify_current_percentiles
Current perspective uses the complete selected interval, not a trailing sample.
"""
import json
import math
from pathlib import Path
import random
import sqlite3
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from daily_valuation.chart import chart
from daily_valuation.service import DEFAULT_DB, read_rows
from daily_valuation.metric_history_backfill import read_snapshots


def verify_metric(items, snapshots, metric, sample_count=20):
    """Independent inclusive empirical CDF; no production rank helper reused."""
    dates = [r['tradeDate'] for r in items]
    if dates != sorted(set(dates)):
        raise AssertionError('duplicate_or_unsorted_chart_dates')
    source = {d: snapshots[d][metric] for d in dates if d in snapshots}
    valid = {d: v for d, v in source.items()
             if type(v) in (int, float) and math.isfinite(v) and v > 0}
    if len(valid) < max(60, sample_count):
        raise AssertionError('insufficient_real_metric_samples')
    by_date = {r['tradeDate']: r for r in items}
    # Verify every source-bound raw value, not just dates whose chart ranks exist.
    for day, value in source.items():
        if by_date[day]['metricValue'] != valid.get(day):
            raise AssertionError('source_chart_metric_mismatch')
        if day not in valid and by_date[day]['percentile'] is not None:
            raise AssertionError('invalid_metric_ranked')
    selected = random.Random(20260831).sample(sorted(valid), sample_count)
    for day in selected:
        expected = 100 * sum(v <= valid[day] for v in valid.values()) / len(valid)
        actual = by_date[day]['percentile']
        if actual is None or not math.isclose(actual, expected, abs_tol=1e-10, rel_tol=0):
            raise AssertionError('independent_rank_mismatch')
    return {'sourceValuesChecked': len(source), 'rankChecks': len(selected),
            'checkedDates': selected, 'sampleDays': len(valid)}


def verify_bands(items, snapshots, metric):
    """Independent full-window source quantiles and every dynamic boundary.

    This verifies current-perspective, homogeneous source snapshot PE/PB data;
    it makes no point-in-time or native-rendering acceptance claim.
    """
    dates = [r['tradeDate'] for r in items]
    if dates != sorted(set(dates)):
        raise AssertionError('duplicate_or_unsorted_chart_dates')
    values = {d: snapshots[d].get(metric) for d in dates if d in snapshots}
    valid = {d: v for d, v in values.items()
             if type(v) in (int, float) and math.isfinite(v) and v > 0}
    if len(valid) < 60:
        raise AssertionError('insufficient_real_band_samples')
    sample = sorted(valid.values())
    cutoffs = {}
    for q in (10, 30, 50, 70, 90):
        position = (len(sample) - 1) * q / 100
        lo, hi = math.floor(position), math.ceil(position)
        cutoffs[f'q{q}'] = sample[lo] * (hi - position) + sample[hi] * (position - lo) if hi != lo else sample[lo]
    checked = 0
    for item in items:
        day, bands = item['tradeDate'], item['bands']
        if day not in valid:
            if any(v is not None for v in bands.values()):
                raise AssertionError('invalid_metric_generated_band')
            continue
        close = item['closePrice']
        if type(close) not in (int, float) or not math.isfinite(close) or close <= 0:
            raise AssertionError('invalid_band_price')
        expected = {q: close / valid[day] * v for q, v in cutoffs.items()}
        for q, value in expected.items():
            actual = bands.get(q)
            if type(actual) not in (int, float) or not math.isclose(actual, value, rel_tol=1e-10, abs_tol=1e-8):
                raise AssertionError('independent_band_value_mismatch')
        if list(bands[q] for q in cutoffs) != sorted(bands[q] for q in cutoffs):
            raise AssertionError('band_order_invalid')
        areas = item['bandAreas']
        if len(areas) != 5:
            raise AssertionError('band_area_count_invalid')
        pairs = [(None,'q10'),('q10','q30'),('q30','q70'),('q70','q90'),('q90',None)]
        for area, (lo, hi) in zip(areas, pairs):
            if (area['lower'] != bands.get(lo) or area['upper'] != bands.get(hi)
                    or area['openLower'] is not (lo is None) or area['openUpper'] is not (hi is None)):
                raise AssertionError('dynamic_band_area_mismatch')
        checked += 1
    return {'bandDaysChecked': checked, 'bandValuesChecked': checked * 5,
            'dynamicAreasChecked': checked * 5}


def verify_regimes(response):
    """Reconcile every segment with daily items, without calling segments()."""
    items = response['items']
    dates = [r['tradeDate'] for r in items]
    if dates != sorted(set(dates)):
        raise AssertionError('regime_dates_not_unique_ordered')
    coverage = response.get('dataCompleteness', {})
    gaps = coverage.get('historicalMissingDates', []) if coverage.get('calendarStatus') == 'normal' else []
    groups = []
    previous = None
    for row in items:
        level = row['valuationLevel']
        if level is not None:
            rank = row['statePercentile']
            if not isinstance(rank, (int, float)) or not math.isfinite(rank) or not 0 <= rank <= 100:
                raise AssertionError('regime_invalid_daily_rank')
            continuous = (previous is not None and previous['valuationLevel'] == level
                          and not any(previous['tradeDate'] < d < row['tradeDate'] for d in gaps))
            if continuous:
                groups[-1].append(row)
            else:
                groups.append([row])
        previous = row
    actual = response['valuationSegments']
    if len(actual) != len(groups):
        raise AssertionError('regime_count_mismatch')
    for segment, group in zip(actual, groups):
        first, last = group[0], group[-1]
        ranks = [r['statePercentile'] for r in group]
        expected = {'level':first['valuationLevel'], 'startDate':first['tradeDate'],
                    'endDate':last['tradeDate'], 'tradingDays':len(group)}
        if any(segment.get(k) != v for k, v in expected.items()):
            raise AssertionError('regime_membership_mismatch')
        p0, p1 = first['closePrice'], last['closePrice']
        valid = all(isinstance(v, (float, int)) and math.isfinite(v) and v > 0 for v in (p0, p1))
        numbers = {'minPercentile':min(ranks), 'maxPercentile':max(ranks),
                   'averagePercentile':sum(ranks)/len(ranks),
                   'indexReturn':(p1-p0)/p0*100 if valid else None}
        for key, value in numbers.items():
            found = segment.get(key)
            if value is None:
                if found is not None:
                    raise AssertionError('regime_numeric_mismatch')
            elif not isinstance(found, (float, int)) or not math.isclose(found, value, rel_tol=1e-10, abs_tol=1e-10):
                raise AssertionError('regime_numeric_mismatch')
    stats = response['statistics']
    for level in response['thresholdConfig']['levels']:
        label = level['label']
        count = sum(r['valuationLevel'] == label for r in items)
        found = stats[label]
        share = count*100/len(items) if items else None
        if found['tradingDays'] != count or (share is None and found['shareOfAllTradingDays'] is not None):
            raise AssertionError('regime_statistics_mismatch')
        if share is not None and not math.isclose(found['shareOfAllTradingDays'], share, abs_tol=1e-10):
            raise AssertionError('regime_statistics_mismatch')
    duration = len(groups[-1]) if items and items[-1]['valuationLevel'] is not None else 0
    if stats['currentDuration'] != duration or stats['missingTradingDays'] != sum(r['valuationLevel'] is None for r in items):
        raise AssertionError('regime_statistics_mismatch')
    return {'segmentsChecked':len(groups), 'segmentDailyRowsChecked':sum(map(len, groups))}


def audit(db, codes=('000300.CSI', '000905.CSI', '000016.SH', '399006.SZ')):
    if not codes or len(set(codes)) != len(codes):
        raise ValueError('explicit_nonempty_unique_index_scope_required')
    report = []
    for code in codes:
        snapshots = read_snapshots(db, code)
        raw = read_rows(db, code)
        prices = {str(d) if '-' in str(d) else f'{str(d)[:4]}-{str(d)[4:6]}-{str(d)[6:]}' : v
                  for d, v in db.execute('SELECT trade_date,close FROM index_daily WHERE code=?', (code,))}
        for metric in ('pe_ttm', 'pb'):
            params = {'metric':metric, 'chartMode':'percentile', 'range':'all',
                      'calculationMode':'current', 'percentilePeriod':'all'}
            response = chart(db, code, params)
            items = response['items']
            if [r['tradeDate'] for r in items] != [r['trade_date'] for r in raw]:
                raise AssertionError('chart_dropped_daily_dates')
            for row in items:
                if row['closePrice'] != prices[row['tradeDate']]:
                    raise AssertionError('database_chart_price_mismatch')
            checked = verify_metric(items, snapshots, metric)
            checked.update(verify_bands(items, snapshots, metric))
            checked.update(verify_regimes(response))
            pit = chart(db, code, {**params, 'calculationMode':'point_in_time'})
            for original, result in zip(raw, pit['items']):
                if not original['pit_verified'] and result['percentile'] is not None:
                    raise AssertionError('snapshot_promoted_to_pit')
            # All chart modes retain the original daily dates and raw values.
            for mode in ('raw', 'valuation_band', 'price_state', 'comparison'):
                other = chart(db, code, {**params, 'chartMode':mode})['items']
                fields = ('tradeDate','closePrice','peTtm','peLyr','pb','psTtm','dividendYield')
                if [[r[k] for k in fields] for r in other] != [[r[k] for k in fields] for r in items]:
                    raise AssertionError('chart_mode_changed_daily_data')
            report.append({'code':code,'metric':metric,'dailyRows':len(items),**checked,
                           'latestDate':items[-1]['tradeDate'], 'latestPercentile':items[-1]['percentile'],
                           'pitSeparation':True,'modeParity':True})
    return report


if __name__ == '__main__':
    with sqlite3.connect(DEFAULT_DB.as_uri() + '?mode=ro', uri=True) as db:
        db.execute('PRAGMA query_only=ON')
        db.execute('BEGIN')  # One consistent read snapshot across all comparisons.
        result = audit(db)
    print(json.dumps({'readOnly':True,'scope':'source_database_chart_contract',
                      'nativeUiVerified':False,'indices':result}, ensure_ascii=True, indent=2))
