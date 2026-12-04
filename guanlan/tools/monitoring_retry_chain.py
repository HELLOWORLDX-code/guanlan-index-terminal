"""Read-only validation of an explicitly identified monitoring retry chain.

No discovery, publication, or rollout admission. The caller must bind the batch
IDs to one execution before using this evidence to close a cohort audit.
"""
from datetime import datetime, timedelta, timezone

from tools.audit_monitoring_rollout_cohort import _read_batch, _validate_partition, DIGEST, monitoring_route


# Four catalogue identities were verified against Tushare ``index_basic`` on
# 2026-09-01.  Their already-recorded *delayed* receipts used the old suffix,
# while the corrected route is required for subsequent requests.  This narrow
# bridge accepts only those old blocked receipts, only through the migration
# day, and never relaxes validation for accepted market rows.
LEGACY_DELAYED_PROVIDER_MIGRATIONS = {
    '000821.SH': ('000821.SH', '000821.CSI', '20260901'),
    '000932.CSI': ('000932.CSI', '000932.SH', '20260901'),
    '000990.SH': ('000990.SH', '000990.CSI', '20260901'),
    '000994.SH': ('000994.SH', '000994.CSI', '20260901'),
}


def _delayed_provider_matches(code, receipt_provider, current_provider, target):
    if receipt_provider == current_provider:
        return True
    migration = LEGACY_DELAYED_PROVIDER_MIGRATIONS.get(code)
    return bool(
        migration
        and receipt_provider == migration[0]
        and current_provider == migration[1]
        and target <= migration[2]
    )


def _batch_instant(value):
    # Legacy worker timestamps are naive China-local datetimes. Never infer
    # their timezone from the machine running the audit.
    if not isinstance(value, str) or len(value) < 19 or value[10] not in ('T', ' '):
        raise ValueError('batch_timestamp_invalid')
    instant = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if instant.utcoffset() is None:
        instant = instant.replace(tzinfo=timezone(timedelta(hours=8)))
    return instant.astimezone(timezone.utc)


def _verified_duplicate_noop(connection, batch_id, rows, accepted, expected_mode):
    """Keep a proven rejected duplicate in the ledger without re-fetching it.

    Only scheduled attempts entirely rejected by append-only protection are
    eligible. Every identity must already have its accepted same-day receipt
    in this exact earlier chain. This is not a successful batch or a way to
    drop empty responses, bad data, unknown failures, or a missing identity.
    """
    target, status, mode, successes, failures = rows['batch']
    if expected_mode != 'scheduled' or mode != 'scheduled' or status != 'exception':
        return False
    if successes != 0 or rows['daily'] or rows['valuation_count'] != 0:
        return False
    # Older price-only databases may predate this table. If present, its
    # schema must be the actual table and this rejected batch must not have
    # written any valuation input, even when it wrote no price rows.
    metric_table = connection.execute(
        "SELECT type FROM sqlite_master WHERE name='index_metrics_daily'").fetchall()
    if metric_table:
        if len(metric_table) != 1 or metric_table[0][0] != 'table':
            return False
        metric_columns = {row[1] for row in connection.execute('PRAGMA table_info(index_metrics_daily)')}
        if 'batch_id' not in metric_columns:
            return False
        if connection.execute('SELECT 1 FROM index_metrics_daily WHERE batch_id=? LIMIT 1', (batch_id,)).fetchone():
            return False
    items, receipts = rows['items'], rows['receipts']
    prior = {row['canonical_code']: row for row in accepted}
    item_codes = {row[0] for row in items}
    if (not items or failures != len(items) or len(item_codes) != len(items)
            or len(receipts) != len(items) or {r[0] for r in receipts} != item_codes
            or not item_codes.issubset(prior)):
        return False
    from tools.cohort_projection import verify_run_ledger
    from guanlan_update_worker import _numeric_row_error
    verify_run_ledger(connection, [batch_id])
    error_rows = connection.execute('SELECT error_code FROM update_runs WHERE batch_id=?', (batch_id,)).fetchall()
    if len(error_rows) != 1 or error_rows[0][0] != 'duplicate_trade_date':
        return False
    by_code = {row[0]: row for row in receipts}
    for item in items:
        code, date, state, error, digest = item
        route, route_error = monitoring_route(code)
        if (date != target or state != 'exception' or error != 'duplicate_trade_date'
                or not isinstance(digest, str) or not DIGEST.fullmatch(digest)
                or route_error or route is None):
            return False
        receipt = by_code[code]
        if receipt[1:] != (route['provider_code'], 'NOT_APPLICABLE', 'blocked', 'unverified',
                           'monitoring_300_index_routes.v1.json', target, '', digest):
            return False
        detail = connection.execute(
            'SELECT code,error_code FROM source_receipt WHERE batch_id=? AND canonical_code=?',
            (batch_id, code)).fetchall()
        if len(detail) != 1 or tuple(detail[0]) != (code, 'duplicate_trade_date'):
            return False
        valid = connection.execute(
            "SELECT close,prev_close,pct_chg FROM index_daily WHERE code=? AND canonical_code=? "
            "AND provider_code=? AND trade_date=? AND batch_id=? AND receipt_digest=? "
            "AND variant='PR' AND quality_status='accepted'",
            (code, code, route['provider_code'], target, prior[code]['batch_id'], prior[code]['receipt_digest'])).fetchall()
        if len(valid) != 1 or _numeric_row_error(dict(close=valid[0][0], pre_close=valid[0][1], pct_chg=valid[0][2])):
            return False
    return True


def inspect_chain(connection, batch_ids, expected_codes, expected_mode, *, require_complete=True):
    def fail(reason):
        return {'status': 'fail', 'error_code': reason, 'receipt_rows': []}

    if (not isinstance(batch_ids, list) or not 1 <= len(batch_ids) <= 64
            or any(not isinstance(b, str) or not b for b in batch_ids)
            or len(set(batch_ids)) != len(batch_ids)
            or not expected_codes or len(set(expected_codes)) != len(expected_codes)):
        return fail('retry_chain_shape_invalid')
    pending, accepted, day, previous_end = set(expected_codes), [], None, None
    duplicate_noop_batches = []
    for batch_id in batch_ids:
        rows, error = _read_batch(connection, batch_id)
        if error:
            return fail(error)
        target, status, mode, successes, failures = rows['batch']
        times = connection.execute(
            'SELECT started_at,ended_at FROM daily_update_batches WHERE batch_id=?',
            (batch_id,)).fetchone()
        try:
            start, end = (_batch_instant(t) for t in times)
        except (ValueError, TypeError, OverflowError):
            return fail('retry_chain_order_invalid')
        if end < start or (previous_end is not None and start < previous_end):
            return fail('retry_chain_order_invalid')
        previous_end = end
        if day is not None and target != day:
            return fail('retry_chain_date_mismatch')
        day = target
        if expected_mode == 'scheduled' and mode == 'scheduled' and status == 'exception':
            try:
                duplicate_noop = _verified_duplicate_noop(connection, batch_id, rows, accepted, expected_mode)
            except (ValueError, TypeError, KeyError, IndexError):
                duplicate_noop = False
            if not duplicate_noop:
                return fail('retry_chain_nonretryable_batch')
            duplicate_noop_batches.append(batch_id)
            continue
        if mode != expected_mode or status not in ('success', 'delayed'):
            return fail('retry_chain_batch_invalid')
        items = rows['items']
        if len(items) != len(pending) or {r[0] for r in items} != pending:
            return fail('retry_chain_pending_set_mismatch')
        good, delayed = [], []
        for row in items:
            if row[1] != target:
                return fail('retry_chain_item_date_mismatch')
            if row[2] == 'updated' and not row[3]:
                good.append(row)
            elif row[2] == 'delayed' and row[3] == 'provider_empty_response':
                delayed.append(row)
            else:
                return fail('retry_chain_nonretryable_item')
        if successes != len(good) or failures != len(delayed):
            return fail('retry_chain_count_mismatch')
        if status != ('delayed' if delayed else 'success'):
            return fail('retry_chain_status_mismatch')
        receipts = {r[0]: r for r in rows['receipts']}
        if len(receipts) != len(rows['receipts']) or set(receipts) != pending:
            return fail('retry_chain_receipt_set_mismatch')
        for item in delayed:
            receipt = receipts[item[0]]
            route, route_error = monitoring_route(item[0])
            if (route_error or route is None or not _delayed_provider_matches(
                    item[0], receipt[1], route['provider_code'], target)
                    or receipt[2:8] != ('PR', 'blocked', 'unverified', 'index_daily', target, target)
                    or not isinstance(item[4], str) or not DIGEST.fullmatch(item[4])
                    or receipt[8] != item[4]):
                return fail('retry_chain_delayed_receipt_invalid')
        # Validate the accepted partition after validating the original batch
        # counts and exact delayed set. Nothing is rewritten in the database.
        good_codes = {r[0] for r in good}
        partition = dict(rows, batch=(target, 'success', mode, len(good), 0), items=good,
                         receipts=[r for r in rows['receipts'] if r[0] in good_codes])
        error, _, safe_rows = _validate_partition(partition, [r[0] for r in good], mode)
        if error:
            return fail(error)
        accepted.extend(dict(row, batch_id=batch_id) for row in safe_rows)
        pending = {r[0] for r in delayed}
    if require_complete and (pending or len(accepted) != len(expected_codes)):
        return fail('retry_chain_incomplete')
    result = {'status': 'pass' if not pending else 'incomplete', 'error_code': '',
            'trade_date': day, 'batch_ids': list(batch_ids),
            'receipt_rows': accepted, 'pending_codes': sorted(pending)}
    if duplicate_noop_batches:
        result['duplicate_noop_batch_ids'] = duplicate_noop_batches
    return result


def validate_chain(connection, batch_ids, expected_codes, expected_mode):
    return inspect_chain(connection, batch_ids, expected_codes, expected_mode, require_complete=True)
