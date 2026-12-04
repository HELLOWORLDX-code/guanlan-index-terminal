"""Read-only market projection of an execution-bound, complete retry chain.

This does not publish or grant rollout admission. Revalidate the chain against
the database on every read; a caller-provided pass flag is never sufficient.
"""
import math

from desktop_monitoring_market_snapshot import _finite_price
from monitoring_scope_evidence import load_monitoring_routes
from tools.monitoring_retry_chain import validate_chain


def read_retry_market_entries(connection, batch_ids, expected_codes,
                              expected_mode, authorized_ui_ids):
    if (not expected_codes or any(code not in authorized_ui_ids for code in expected_codes)
            or any('930903' in code or '930903' in authorized_ui_ids[code]
                   for code in expected_codes)
            or len({authorized_ui_ids[code] for code in expected_codes}) != len(expected_codes)):
        raise ValueError('retry_market_identity_invalid')
    result = validate_chain(connection, batch_ids, expected_codes, expected_mode)
    if result['status'] != 'pass':
        raise ValueError(result['error_code'])
    routes, error = load_monitoring_routes()
    if error:
        raise ValueError(error)
    entries = []
    for receipt in result['receipt_rows']:
        code = receipt['canonical_code']
        route = routes.get(code)
        if route is None:
            raise ValueError('retry_market_route_invalid')
        rows = connection.execute(
            '''SELECT trade_date,close,prev_close FROM index_daily
               WHERE code=? AND canonical_code=? AND provider_code=?
                 AND variant='PR' AND quality_status='accepted'
                 AND trade_date=? AND batch_id=? AND receipt_digest=?''',
            (code, code, route['provider_code'], result['trade_date'],
             receipt['batch_id'], receipt['receipt_digest'])).fetchall()
        if len(rows) != 1:
            raise ValueError('retry_market_row_identity_invalid')
        day, raw_close, raw_previous = rows[0]
        close, previous = _finite_price(raw_close), _finite_price(raw_previous)
        if close is None or previous is None:
            raise ValueError('retry_market_price_invalid')
        change = (close - previous) / previous * 100.0
        if not math.isfinite(change) or abs(change) > 1_000_000.0:
            raise ValueError('retry_market_change_invalid')
        entries.append(dict(canonicalId=authorized_ui_ids[code], dataDate=day,
                            close=round(close, 8), previousClose=round(previous, 8),
                            percentChange=round(change, 6)))
    return sorted(entries, key=lambda entry: entry['canonicalId'])


def merge_retry_market_entries(ordinary, recovered):
    """Never downgrade a newer point or silently resolve same-day conflicts."""
    merged = {}
    for group in (ordinary, recovered):
        seen = set()
        for entry in group:
            identity = entry['canonicalId']
            if identity in seen:
                raise ValueError('retry_market_duplicate_identity')
            seen.add(identity)
            prior = merged.get(identity)
            if prior is not None and prior['dataDate'] == entry['dataDate'] and prior != entry:
                raise ValueError('retry_market_same_date_conflict')
            if prior is None or prior['dataDate'] < entry['dataDate']:
                merged[identity] = dict(entry)
    return [merged[key] for key in sorted(merged)]
