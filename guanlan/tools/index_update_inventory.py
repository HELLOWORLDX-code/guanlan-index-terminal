"""Read-only per-index work queue; coverage is not licence or release approval."""
from __future__ import annotations

import json
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def inventory(db, routes, schedule, metric_codes, metric_license_statuses=None):
    """Keep historical availability separate from configured automatic scope."""
    metric_license_statuses = metric_license_statuses or {}
    prices = {r[0]: r[1:] for r in db.execute(
        'SELECT code,MIN(trade_date),MAX(trade_date),COUNT(*) FROM index_daily GROUP BY code')}
    # This is a retained-data reference, NOT today's exchange calendar or a
    # claim that a suspended/discontinued index should have new observations.
    reference = max((prices[c][1] for c in routes if c in prices), default=None)
    fields = {}
    metric_columns = {row[1] for row in db.execute('PRAGMA table_info(index_metrics_daily)')}
    accepted_filter = " WHERE quality_status='accepted'" if 'quality_status' in metric_columns else ''
    legacy_identity_rows = 0
    canonical_identity_rows = 0
    if 'canonical_code' in metric_columns:
        legacy_identity_rows = db.execute(
            f"SELECT COUNT(*) FROM index_metrics_daily{accepted_filter}"
            + (" AND" if accepted_filter else " WHERE")
            + " COALESCE(canonical_code,'')=''"
        ).fetchone()[0]
        canonical_identity_rows = db.execute(
            f"SELECT COUNT(*) FROM index_metrics_daily{accepted_filter}"
            + (" AND" if accepted_filter else " WHERE")
            + " COALESCE(canonical_code,'')<>''"
        ).fetchone()[0]
    for code, metric, first, last, count in db.execute(
        'SELECT code,metric,MIN(trade_date),MAX(trade_date),COUNT(*) '
        f'FROM index_metrics_daily{accepted_filter} GROUP BY code,metric'):
        fields.setdefault(code, {})[metric] = {
            'firstDate': first, 'lastDate': last, 'retainedRows': count,
            'evidenceStatus': 'retained_not_revalidated'}
    active = set(schedule.get('active_codes', [])) if schedule.get('status') == 'ready' else set()
    latest_price_attempts = {}
    update_item_columns = {
        row[1] for row in db.execute('PRAGMA table_info(daily_update_items)')}
    required_attempt_columns = {
        'code', 'target_trade_date', 'status', 'attempt_count',
        'last_valid_date', 'error_code', 'updated_at'}
    if required_attempt_columns.issubset(update_item_columns):
        # A later recovery write for an older trade date must not eclipse the
        # current target-day failure.  Match the authenticated desktop status
        # projection: target date first, then update time and rowid.
        for attempt in db.execute(
                'SELECT code,target_trade_date,status,attempt_count,last_valid_date,'
                'error_code,updated_at FROM daily_update_items '
                'ORDER BY code,target_trade_date DESC,updated_at DESC,rowid DESC'):
            latest_price_attempts.setdefault(attempt[0], {
                'targetTradeDate': attempt[1],
                'status': attempt[2],
                'attemptCount': attempt[3],
                'lastValidDate': attempt[4],
                'errorCode': attempt[5] or None,
                'updatedAt': attempt[6],
            })
    research_days = {}
    research_tables = {row[0] for row in db.execute(
        "SELECT name FROM sqlite_master WHERE type='table'")}
    if 'daily_research_record' in research_tables:
        for code, days, pit_days in db.execute(
            "SELECT index_code,COUNT(*),SUM(CASE WHEN pit_verified=1 THEN 1 ELSE 0 END) "
            "FROM daily_research_record GROUP BY index_code"):
            research_days[code] = {'recordDays': int(days),
                                   'pitDefinitionEligibleDays': int(pit_days or 0)}
    from daily_valuation.metric_history_backfill import ROUTES, read_snapshots
    rows = []
    for code in sorted(routes):
        if '930903' in code:
            raise ValueError('prohibited_inventory_identity')
        price = prices.get(code)
        behind = bool(price and reference and price[1] < reference)
        latest_attempt = latest_price_attempts.get(code)
        empty_attempt_explains_gap = bool(
            latest_attempt
            and latest_attempt['errorCode'] == 'provider_empty_response'
            and (price is None or latest_attempt['targetTradeDate'] > price[1]))
        if price is not None and not behind:
            price_coverage_state = 'current_at_retained_reference'
            price_missing_reason = None
        elif empty_attempt_explains_gap:
            price_coverage_state = 'source_returned_empty'
            price_missing_reason = 'provider_empty_response'
        elif price is None:
            price_coverage_state = 'retained_history_missing'
            price_missing_reason = 'price_history_missing'
        else:
            price_coverage_state = 'retained_history_behind_reference'
            price_missing_reason = 'price_history_behind_retained_reference'
        snapshots = read_snapshots(db, code) if code in ROUTES else {}
        metric_configured = code in metric_codes
        # Contract presence and previous successful fetches do not establish
        # index_dailybasic licence evidence or a natural scheduled run.
        actions = []
        if code not in active:
            actions.append('await_price_cohort_audit')
        if not price:
            actions.append('price_history_missing')
        elif behind:
            actions.append('review_price_gap_or_index_lifecycle')
        if code in ROUTES:
            if not snapshots:
                actions.append('metric_history_missing')
            if not metric_configured:
                actions.append('metric_contract_not_admitted')
            actions.append('verify_dailybasic_endpoint_license')
        else:
            actions.append('find_index_specific_metric_source')
        rows.append({
            'indexCode': code,
            'priceHistory': None if price is None else {
                'firstDate': price[0], 'lastDate': price[1], 'retainedRows': price[2]},
            'priceScheduleAdmitted': code in active,
            'priceBehindRetainedReference': behind,
            'priceCoverageState': price_coverage_state,
            'priceMissingReason': price_missing_reason,
            'latestPriceAttempt': latest_attempt,
            'retainedMetrics': fields.get(code, {}),
            'dailyResearchCoverage': research_days.get(code, {
                'recordDays': 0, 'pitDefinitionEligibleDays': 0}),
            'metricSnapshotDays': len(snapshots),
            'metricSnapshotLatestDate': max(snapshots) if snapshots else None,
            'metricContractConfigured': metric_configured,
            'metricScheduleIntersection': metric_configured and code in active,
            'automaticMetricAcceptance': metric_license_statuses.get(
                code, 'not_verified' if metric_configured else 'not_configured'),
            'nextActions': actions,
        })
    active_metric_rows = [r for r in rows if r['retainedMetrics']]
    metric_field_coverage = {}
    for row in active_metric_rows:
        for metric, coverage in row['retainedMetrics'].items():
            summary = metric_field_coverage.setdefault(metric, {
                'identityCount': 0, 'retainedRows': 0, 'latestDate': None})
            summary['identityCount'] += 1
            summary['retainedRows'] += coverage['retainedRows']
            if summary['latestDate'] is None or coverage['lastDate'] > summary['latestDate']:
                summary['latestDate'] = coverage['lastDate']
    return {'schema': 'index-update-inventory-v1',
            'generatedAt': datetime.now(timezone.utc).isoformat(),
            'scope': 'reviewed_domestic_monitoring_routes_not_global_coverage',
            'latestRetainedPriceDate': reference,
            'metricDatabaseCoverage': metric_field_coverage,
            'counts': {'indices': len(rows),
                       'retainedPrice': sum(r['priceHistory'] is not None for r in rows),
                       'priceBehindRetainedReference': sum(r['priceBehindRetainedReference'] for r in rows),
                       'priceSourceReturnedEmpty': sum(
                           r['priceCoverageState'] == 'source_returned_empty' for r in rows),
                       'priceHistoryMissing': sum(
                           r['priceCoverageState'] == 'retained_history_missing' for r in rows),
                       'priceScheduleAdmitted': sum(r['priceScheduleAdmitted'] for r in rows),
                       'admittedPriceAtRetainedReference': sum(
                           r['priceScheduleAdmitted'] and r['priceHistory'] is not None
                           and r['priceHistory']['lastDate'] == reference for r in rows),
                       'metricHistorySnapshots': sum(r['metricSnapshotDays'] > 0 for r in rows),
                       'metricDatabaseIdentities': len(active_metric_rows),
                       'metricDatabaseRows': sum(
                           metric['retainedRows'] for r in active_metric_rows
                           for metric in r['retainedMetrics'].values()),
                       'metricRowsWithCanonicalIdentity': canonical_identity_rows,
                       'legacyMetricRowsWithoutCanonicalIdentity': legacy_identity_rows,
                       'metricDatabaseAtRetainedReference': sum(
                           any(metric['lastDate'] == reference for metric in r['retainedMetrics'].values())
                           for r in active_metric_rows),
                       'dailyResearchIdentities': sum(
                           r['dailyResearchCoverage']['recordDays'] > 0 for r in rows),
                       'dailyResearchRows': sum(
                           r['dailyResearchCoverage']['recordDays'] for r in rows),
                       'pitDefinitionEligibleIdentities': sum(
                           r['dailyResearchCoverage']['pitDefinitionEligibleDays'] > 0 for r in rows),
                       'pitDefinitionEligibleDays': sum(
                           r['dailyResearchCoverage']['pitDefinitionEligibleDays'] for r in rows),
                       'admittedMetricHistorySnapshots': sum(
                           r['priceScheduleAdmitted'] and r['metricSnapshotDays'] > 0 for r in rows),
                       'admittedMetricContracts': sum(
                           r['priceScheduleAdmitted'] and r['metricContractConfigured'] for r in rows),
                       'metricScheduleIntersection': sum(r['metricScheduleIntersection'] for r in rows)},
            'items': rows}


def main():
    from monitoring_scope_evidence import load_monitoring_routes
    from tools.resolve_authorized_monitoring_schedule import resolve
    from basic_metrics_monitor import admitted_metric_codes, _load_admission, metric_permit_verdict
    from daily_valuation.service import DEFAULT_DB
    routes, route_error = load_monitoring_routes()
    metrics, metric_error = admitted_metric_codes()
    if route_error or metric_error:
        print(json.dumps({'status': 'restricted', 'error_code': route_error or metric_error}))
        return 1
    metric_routes, metric_routes_error = _load_admission()
    if metric_routes_error:
        print(json.dumps({'status': 'restricted', 'error_code': metric_routes_error}))
        return 1
    checked_at = datetime.now(timezone.utc)
    metric_license_statuses = {}
    for code in metrics:
        verdict = metric_permit_verdict(code, checked_at, metric_routes)
        metric_license_statuses[code] = (
            'verified' if verdict.license_status == 'tushare_entitled'
            else verdict.reason or 'license_unverified'
        )
    db = sqlite3.connect(DEFAULT_DB.as_uri() + '?mode=ro', uri=True)
    try:
        db.execute('PRAGMA query_only=ON')
        db.execute('BEGIN')
        result = inventory(db, routes, resolve(), metrics, metric_license_statuses)
    finally:
        db.close()
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
