"""Read-only real daily source/DB/chart/HTTP parity, without provider calls.

Uses every row of an explicit completed interval, not ten sampled prices.
This validates the chart payload, not native rendering or touch interaction.
"""
from contextlib import closing
from datetime import date
from http.server import ThreadingHTTPServer
import argparse
from copy import deepcopy
import json
import math
from pathlib import Path
import sys
import threading
from urllib.parse import urlencode
from urllib.request import ProxyHandler, build_opener

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from daily_valuation.cli import handler, query, read_connection
from daily_valuation.service import DEFAULT_DB
from tools.verify_recent_daily_continuity import audit


def verify_payload(expected, received, minimum_days=20, allow_missing_metric_rows=False):
    """Ignore only generation time; all dated values/metadata must agree."""
    if minimum_days < 20:
        raise ValueError('minimum_twenty_days')
    left = deepcopy(expected)
    right = deepcopy(received)
    for body in (left, right):
        body.pop('calculatedAt', None)
        latest = body.get('latest')
        if isinstance(latest, dict):
            latest.pop('calculatedAt', None)
        items = body.get('items')
        if isinstance(items, list):
            for item in items:
                if isinstance(item, dict):
                    item.pop('calculatedAt', None)
    # Completeness is checked at request time too. Preserve every coverage
    # count/status and every source timestamp; exclude only this request clock.
    for body in (left, right):
        if 'dataCompleteness' in body:
            body['dataCompleteness'] = {k: v for k, v in body['dataCompleteness'].items()
                                        if k != 'coverageCheckedAt'}
    if left != right:
        keys = sorted(k for k in left.keys() | right.keys() if left.get(k) != right.get(k))
        raise AssertionError('http_chart_payload_mismatch:' + ','.join(keys))
    items = received['items']
    days = [item['tradeDate'] for item in items]
    if len(days) < minimum_days or days != sorted(set(days)):
        raise AssertionError('insufficient_or_duplicate_daily_rows')
    if received['frequency'] != 'daily':
        raise AssertionError('not_daily')
    for item in items:
        close = item['closePrice']
        if (isinstance(close, bool) or not isinstance(close, (float, int))
                or not math.isfinite(close) or close <= 0 or len(item['bands']) != 5):
            raise AssertionError('missing_real_metric_or_band')
        metric = item['metricValue']
        band_values = list(item['bands'].values())
        if metric is None and allow_missing_metric_rows:
            if any(value is not None for value in band_values) or item['percentile'] is not None:
                raise AssertionError('partial_missing_metric_row')
            continue
        values = [metric, *band_values]
        if any(isinstance(v, bool) or not isinstance(v, (float, int))
               or not math.isfinite(v) or v <= 0 for v in values):
            raise AssertionError('missing_real_metric_or_band')
        rank = item['percentile']
        if isinstance(rank, bool) or not isinstance(rank, (float, int)) or not 0 <= rank <= 100:
            raise AssertionError('invalid_percentile')
    return len(items)


def run(start, end):
    # First independently replay calendar receipts, source metrics, original
    # database prices and the five band formulas for every admitted route.
    with closing(read_connection(DEFAULT_DB)) as db:
        db.execute('BEGIN')
        source_results = audit(db, start, end)
    if len({row['code'] for row in source_results}) < 3:
        raise AssertionError('minimum_three_real_indices')
    results = []
    server = ThreadingHTTPServer(('127.0.0.1', 0), handler(DEFAULT_DB))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    opener = build_opener(ProxyHandler({}))
    try:
        for source in source_results:
            params = dict(metric=source['metric'], chartMode='valuation_band',
                          startDate=str(start), endDate=str(end),
                          calculationMode='current', percentilePeriod='all', frequency='daily')
            expected = query(DEFAULT_DB, source['code'], params, chart_request=True)
            url = (f'http://127.0.0.1:{server.server_port}/api/indexes/'
                   f"{source['code']}/valuation/chart?{urlencode(params)}")
            with opener.open(url, timeout=60) as reply:
                received = json.load(reply)
            count = verify_payload(expected, received)
            if count != source['dailyRows'] or count != source['bandDays']:
                raise AssertionError('source_api_coverage_changed')
            results.append({**source, 'httpRowsChecked': count, 'httpPayloadEqual': True})
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
    return dict(readOnly=True, externalNetwork=False, indices=results,
                calculationMode='current', nativeRendering='not_verified_by_this_audit')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--start', type=date.fromisoformat, required=True)
    parser.add_argument('--end', type=date.fromisoformat, required=True)
    args = parser.parse_args()
    if args.start > args.end or args.end >= date.today():
        parser.error('completed historical interval required')
    print(json.dumps(run(args.start, args.end), ensure_ascii=True, indent=2))
