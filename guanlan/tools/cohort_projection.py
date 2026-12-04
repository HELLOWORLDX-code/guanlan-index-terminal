"""Complete later-cohort projections and authenticated value-audit receipts.

Bindings contain execution IDs only, never prices or rollout permission. Both
desktop readers revalidate every bound chain against append-only source rows.
Only a subsequent independent status/market readback can issue a v6 pass.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import re
import sqlite3
from contextlib import closing
from contextvars import ContextVar
from datetime import datetime, timedelta, timezone
from pathlib import Path

from desktop_monitoring_snapshot import (
    RUNTIME_DB, SNAPSHOT_DIRECTORY, _canonical_json, _read_regular, _write_atomic,
    _is_safe_directory, _load_authorized_ui_ids,
)
from tools.audit_first5_monitoring_e2e import (
    _load_desktop_status_key, verify_desktop_market_envelope, verify_desktop_status_envelope,
)

COUNTS = {'cohort-02-next60': 60, 'cohort-03-next150': 150, 'cohort-04-remaining69': 69}
BINDING_SCHEMA = 'guanlan.complete-cohort-bindings.v1'
BINDING_FILE = 'complete-cohort-bindings.v1.json'
PASS_SCHEMA = 'guanlan-monitoring-cohort-audit-v6'
COMPLETION_SCHEMA = 'guanlan-monitoring-cohort-completion-v1'
# Only the finalizer's exact prepared receipt can participate in its private
# post-publication check. Other processes/contexts still require completion.
_preparing_pass = ContextVar('preparing_cohort_pass', default=None)
UUID = re.compile(r'^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$')
DIGEST = re.compile(r'^[0-9a-f]{64}$')
PASS_KEYS = {'schema', 'cohort_id', 'batch_ids', 'trade_date', 'status', 'error_code',
             'exit_code', 'completed_at', 'monitoring_only', 'formal_valuation',
             'route_count', 'receipt_count', 'evidence_digest',
             'desktop_status_sha256', 'desktop_market_sha256', 'market_values_digest', 'source_values_digest'}


def utc_now():
    return datetime.now(timezone.utc)


def validate_binding(cohort, batches):
    if (cohort not in {*COUNTS, 'scheduled'} or not isinstance(batches, list) or not 1 <= len(batches) <= 64
            or any(not isinstance(b, str) or not UUID.fullmatch(b) for b in batches)
            or len(set(batches)) != len(batches)):
        raise ValueError('complete_cohort_binding_invalid')


def load_bindings(directory, key):
    path = Path(directory) / BINDING_FILE
    if not path.exists() and not path.is_symlink():
        return {}
    raw = _read_regular(path, 32768)
    if raw is None:
        raise ValueError('complete_cohort_binding_unreadable')
    try:
        value = json.loads(raw)
        if (not isinstance(value, dict) or set(value) != {'schema', 'bindings', 'hmacSha256'}
                or value['schema'] != BINDING_SCHEMA or not isinstance(value['bindings'], dict)
                or not 1 <= len(value['bindings']) <= len(COUNTS) + 1):
            raise ValueError('complete_cohort_binding_invalid')
        for cohort, batches in value['bindings'].items():
            validate_binding(cohort, batches)
        signed = _canonical_json({'schema': BINDING_SCHEMA, 'bindings': value['bindings']})
        expected = hmac.new(key, signed, hashlib.sha256).hexdigest()
        if not isinstance(value['hmacSha256'], str) or not hmac.compare_digest(value['hmacSha256'], expected):
            raise ValueError('complete_cohort_binding_signature_invalid')
        return value['bindings']
    except (UnicodeError, json.JSONDecodeError, TypeError) as error:
        raise ValueError('complete_cohort_binding_invalid') from error


def read_binding_points(connection, bindings, ui_ids, *, source_rows=None):
    from tools.run_monitoring_rollout_cohort import load_plan
    from tools.retry_market_projection import read_retry_market_entries, merge_retry_market_entries
    plan, error = load_plan()
    if error or plan is None:
        raise ValueError(error or 'complete_cohort_plan_invalid')
    points = []
    for cohort, batches in sorted(bindings.items()):
        validate_binding(cohort, batches)
        if cohort == 'scheduled':
            codes = scheduled_codes(connection, batches)
            mode = 'scheduled'
        else:
            codes = plan.get(cohort)
            if not isinstance(codes, list) or len(codes) != COUNTS[cohort]:
                raise ValueError('complete_cohort_scope_invalid')
            mode = f'monitoring-{cohort}'
        verify_run_ledger(connection, batches)
        group = read_retry_market_entries(connection, batches, codes, mode, ui_ids)
        raw_rows = read_source_values(connection, batches, codes, mode)
        if source_rows is not None:
            source_rows.extend(raw_rows)
        points = merge_retry_market_entries(points, group)
    return points


def read_source_values(connection, batches, codes, mode):
    """Recheck and bind provider-declared changes as well as actual prices."""
    from tools.monitoring_retry_chain import validate_chain
    from monitoring_scope_evidence import load_monitoring_routes
    from guanlan_update_worker import _numeric_row_error
    chain = validate_chain(connection, batches, codes, mode)
    if chain.get('status') != 'pass':
        raise ValueError('complete_cohort_source_chain_invalid')
    routes, error = load_monitoring_routes()
    if error:
        raise ValueError(error)
    values = []
    for receipt in chain['receipt_rows']:
        code = receipt['canonical_code']
        route = routes.get(code)
        if route is None:
            raise ValueError('complete_cohort_source_route_invalid')
        rows = connection.execute(
            "SELECT close,prev_close,pct_chg FROM index_daily WHERE code=? AND canonical_code=? "
            "AND provider_code=? AND variant='PR' AND quality_status='accepted' "
            "AND trade_date=? AND batch_id=? AND receipt_digest=?",
            (code, code, route['provider_code'], chain['trade_date'], receipt['batch_id'],
             receipt['receipt_digest'])).fetchall()
        if len(rows) != 1:
            raise ValueError('complete_cohort_source_identity_invalid')
        close, previous, change = rows[0]
        if _numeric_row_error(dict(close=close, pre_close=previous, pct_chg=change)):
            raise ValueError('complete_cohort_source_numeric_invalid')
        values.append([code, chain['trade_date'], close, previous, change])
    return sorted(values)


def source_values_digest(cohort, batches):
    ids, error = _load_authorized_ui_ids()
    if error:
        raise ValueError(error)
    with closing(sqlite3.connect(RUNTIME_DB.resolve().as_uri() + '?mode=ro', uri=True)) as connection:
        connection.execute('PRAGMA query_only=ON')
        connection.execute('BEGIN')
        rows = []
        read_binding_points(connection, {cohort: batches}, ids, source_rows=rows)
    return hashlib.sha256(_canonical_json(sorted(rows))).hexdigest()


def scheduled_codes(connection, batches):
    from tools.historical_monitoring_scope import scope_at_batch_start
    row = connection.execute('SELECT started_at FROM daily_update_batches WHERE batch_id=?', (batches[0],)).fetchone()
    if row is None:
        raise ValueError('complete_scheduled_batch_missing')
    codes, error = scope_at_batch_start(row[0])
    if error or not codes:
        raise ValueError(error or 'complete_scheduled_scope_invalid')
    return list(codes)


def verify_run_ledger(connection, batches):
    """Do not accept detached item receipts without their real run ledger."""
    for batch_id in batches:
        batch = connection.execute(
            'SELECT target_trade_date,status,success_count,fail_count,mode,started_at,ended_at '
            'FROM daily_update_batches WHERE batch_id=?', (batch_id,)).fetchall()
        runs = connection.execute(
            'SELECT target_trade_date,status,success_count,fail_count,mode,started_at,ended_at,retry_count '
            'FROM update_runs WHERE batch_id=?', (batch_id,)).fetchall()
        if (len(batch) != 1 or len(runs) != 1 or tuple(runs[0][:7]) != tuple(batch[0])
                or type(runs[0][7]) is not int or not 0 <= runs[0][7] <= 4):
            raise ValueError('complete_cohort_run_linkage_invalid')


def values_digest(points):
    return hashlib.sha256(_canonical_json(sorted(points, key=lambda p: p['canonicalId']))).hexdigest()


def inspect_scheduled_history(project_root, trade_date, *, batch_id):
    """Replay an already recorded pass against its immutable historical rows.

    This is NOT today's desktop audit and never grants admission on its own.
    The caller must compare the recomputed evidence digest with the original
    passed receipt. Today's mutable desktop envelope is intentionally unused.
    Every scheduled attempt through the bound tail is included, not a chosen
    subset of successful rows. Later attempts cannot rewrite that old scope.
    """
    from tools.monitoring_retry_chain import validate_chain, _batch_instant
    if not isinstance(batch_id, str) or not UUID.fullmatch(batch_id):
        raise ValueError('historical_scheduled_batch_invalid')
    if not isinstance(trade_date, str) or not re.fullmatch(r'[0-9]{8}', trade_date):
        raise ValueError('historical_scheduled_date_invalid')
    ids, error = _load_authorized_ui_ids()
    if error:
        raise ValueError(error)
    database = Path(project_root) / 'data' / 'guanlan_mvp.db'
    connection = sqlite3.connect(database.resolve().as_uri() + '?mode=ro', uri=True)
    try:
        connection.execute('PRAGMA query_only=ON')
        connection.execute('BEGIN')
        tail = connection.execute(
            'SELECT target_trade_date,mode,started_at FROM daily_update_batches WHERE batch_id=?',
            (batch_id,)).fetchone()
        if tail is None or tail[0] != trade_date or tail[1] != 'scheduled':
            raise ValueError('historical_scheduled_tail_invalid')
        cutoff = _batch_instant(tail[2])
        rows = connection.execute(
            "SELECT batch_id,started_at FROM daily_update_batches WHERE target_trade_date=? "
            "AND mode='scheduled' ORDER BY started_at,batch_id LIMIT 257", (trade_date,)).fetchall()
        if len(rows) > 256:
            raise ValueError('historical_scheduled_attempt_limit')
        ordered = sorted((_batch_instant(start), identifier) for identifier, start in rows)
        batches = [identifier for instant, identifier in ordered if instant <= cutoff]
        if not batches or len(batches) > 64 or batches[-1] != batch_id:
            raise ValueError('historical_scheduled_tail_ambiguous')
        codes = scheduled_codes(connection, batches)
        verify_run_ledger(connection, batches)
        chain = validate_chain(connection, batches, codes, 'scheduled')
        if chain.get('status') != 'pass' or chain.get('trade_date') != trade_date:
            raise ValueError('historical_scheduled_chain_incomplete')
        points = read_binding_points(connection, {'scheduled': batches}, ids)
        if connection.execute('SELECT COUNT(*) FROM valuation_daily').fetchone()[0] != 0:
            raise ValueError('formal_valuation_must_remain_disabled')
        return {'receipt_rows': chain['receipt_rows'], 'value_digest': values_digest(points)}
    finally:
        connection.close()


def inspect_scheduled_projection(project_root, trade_date, *, batch_id=None):
    """Re-read the complete scheduled scope and display, never a last subset."""
    from tools.historical_monitoring_scope import rollout_for_scope
    from tools.monitoring_retry_chain import validate_chain
    directory = Path(project_root) / 'runtime' / 'desktop_monitoring_status'
    if not (directory / BINDING_FILE).exists():
        return None
    key = _load_desktop_status_key(directory, 'complete_cohort_key_invalid')
    bindings = load_bindings(directory, key)
    batches = bindings.get('scheduled')
    if not batches or (batch_id is not None and batch_id != batches[-1]):
        return None
    ids, error = _load_authorized_ui_ids()
    if error:
        raise ValueError(error)
    connection = sqlite3.connect((Path(project_root) / 'data' / 'guanlan_mvp.db').resolve().as_uri() + '?mode=ro', uri=True)
    try:
        connection.execute('PRAGMA query_only=ON')
        connection.execute('BEGIN')
        codes = scheduled_codes(connection, batches)
        chain = validate_chain(connection, batches, codes, 'scheduled')
        if chain.get('status') != 'pass':
            raise ValueError(chain.get('error_code') or 'complete_scheduled_chain_invalid')
        if chain.get('trade_date') != trade_date:
            return None
        points = read_binding_points(connection, {'scheduled': batches}, ids)
        if connection.execute('SELECT COUNT(*) FROM valuation_daily').fetchone()[0] != 0:
            raise ValueError('formal_valuation_must_remain_disabled')
    finally:
        connection.close()
    required = frozenset(p['canonicalId'] for p in points)
    expected = {p['canonicalId']: (p['dataDate'], p['close'], p['previousClose']) for p in points}
    before = projection_hashes(directory)
    verify_desktop_status_envelope(directory / 'monitoring-status.envelope.json', trade_date,
        required_ids=required, expected_rollout=rollout_for_scope(tuple(codes)))
    verify_desktop_market_envelope(directory / 'monitoring-market.envelope.json', trade_date,
                                  expected, required_ids=required)
    if before != projection_hashes(directory):
        raise ValueError('complete_cohort_projection_changed')
    return {
        'e2e': dict(status='pass', trade_date=trade_date, batch_status='success',
                    accepted_monitoring_rows=len(codes), expected_monitoring_rows=len(codes),
                    formal_valuation_rows=0, desktop_status_envelope='verified',
                    desktop_market_envelope='verified',
                    audited_at=datetime.now(timezone.utc).isoformat(timespec='seconds')),
        'receipt_rows': chain['receipt_rows'], 'value_digest': values_digest(points),
    }


def stage_binding(cohort, batches, *, database=RUNTIME_DB, directory=SNAPSHOT_DIRECTORY):
    """Save only a fully verified complete chain; do not admit any cohort."""
    from tools.market_publication_lock import market_publication_lock
    validate_binding(cohort, batches)
    if Path(database).resolve() != RUNTIME_DB.resolve():
        raise ValueError('runtime_db_required')
    ids, error = _load_authorized_ui_ids()
    if error:
        raise ValueError(error)
    with market_publication_lock(Path(directory)):
        key = _load_desktop_status_key(Path(directory), 'complete_cohort_key_invalid')
        bindings = load_bindings(directory, key)
        connection = sqlite3.connect(Path(database).resolve().as_uri() + '?mode=ro', uri=True)
        try:
            connection.execute('PRAGMA query_only=ON')
            connection.execute('BEGIN')
            points = read_binding_points(connection, {cohort: batches}, ids)
            if cohort in bindings:
                old = read_binding_points(connection, {cohort: bindings[cohort]}, ids)
                if old and points[0]['dataDate'] < old[0]['dataDate']:
                    raise ValueError('complete_cohort_date_regression')
                from tools.retry_market_projection import merge_retry_market_entries
                merge_retry_market_entries(old, points)
            bindings[cohort] = list(batches)
            read_binding_points(connection, bindings, ids)
        finally:
            connection.close()
        body = {'schema': BINDING_SCHEMA, 'bindings': bindings}
        signature = hmac.new(key, _canonical_json(body), hashlib.sha256).hexdigest()
        _write_atomic(Path(directory) / BINDING_FILE, _canonical_json(dict(body, hmacSha256=signature)))
    return points


def validate_pass(body, now=None):
    if not isinstance(body, dict) or set(body) != PASS_KEYS:
        raise ValueError('complete_cohort_audit_shape_invalid')
    validate_binding(body['cohort_id'], body['batch_ids'])
    if (body['cohort_id'] not in COUNTS or body['schema'] != PASS_SCHEMA or body['status'] != 'pass' or body['error_code'] != ''
            or type(body['exit_code']) is not int or body['exit_code'] != 0
            or body['monitoring_only'] is not True or body['formal_valuation'] != 'disabled'
            or any(type(body[k]) is not int or body[k] != COUNTS[body['cohort_id']]
                   for k in ('route_count', 'receipt_count'))
            or any(not isinstance(body[k], str) or not DIGEST.fullmatch(body[k])
                   for k in ('evidence_digest', 'desktop_status_sha256', 'desktop_market_sha256', 'market_values_digest', 'source_values_digest'))):
        raise ValueError('complete_cohort_audit_invalid')
    try:
        day = datetime.strptime(body['trade_date'], '%Y%m%d').date()
        completed = datetime.fromisoformat(body['completed_at'].replace('Z', '+00:00'))
        if (len(body['trade_date']) != 8 or completed.tzinfo is None
                or day > completed.astimezone(timezone(timedelta(hours=8))).date()
                or completed > (now or datetime.now(timezone.utc)) + timedelta(minutes=5)):
            raise ValueError()
    except (ValueError, TypeError, AttributeError):
        raise ValueError('complete_cohort_audit_time_invalid') from None


def projection_hashes(directory):
    result = {}
    for filename, field in (('monitoring-status.envelope.json', 'desktop_status_sha256'),
                            ('monitoring-market.envelope.json', 'desktop_market_sha256')):
        raw = _read_regular(Path(directory) / filename, 256 * 1024)
        if raw is None:
            raise ValueError('complete_cohort_projection_unreadable')
        result[field] = hashlib.sha256(raw).hexdigest()
    return result


def write_pass(body, audit_directory, directory=SNAPSHOT_DIRECTORY):
    from tools.market_publication_lock import market_publication_lock
    with market_publication_lock(Path(directory)):
        return _write_prepared_pass(body, audit_directory, directory)


def _write_prepared_pass(body, audit_directory, directory):
    validate_pass(body)
    if any(body[k] != v for k, v in projection_hashes(directory).items()):
        raise ValueError('complete_cohort_projection_changed')
    if not _is_safe_directory(Path(audit_directory)):
        raise ValueError('complete_cohort_audit_directory_invalid')
    key = _load_desktop_status_key(Path(directory), 'complete_cohort_key_invalid')
    signature = hmac.new(key, _canonical_json(body), hashlib.sha256).hexdigest()
    raw = _canonical_json(dict(body, hmac_sha256=signature))
    path = Path(audit_directory) / (
        f"cohort-monitoring-audit-{body['cohort_id']}-{body['trade_date']}-v6-{hashlib.sha256(raw).hexdigest()}.json")
    if path.exists():
        if _read_regular(path, 32768) != raw:
            raise ValueError('complete_cohort_immutable_conflict')
    else:
        _write_atomic(path, raw)
    return path


def completion_path(path):
    return Path(path).with_suffix('.complete')


def read_completion(path, raw_pass, directory, now=None):
    raw = _read_regular(completion_path(path), 32768)
    if raw is None:
        raise ValueError('complete_cohort_not_admitted')
    try:
        value = json.loads(raw)
        if (not isinstance(value, dict) or set(value) != {
                'schema', 'pass_sha256', 'post_status_sha256', 'admitted_at', 'hmac_sha256'}
                or value['schema'] != COMPLETION_SCHEMA
                or value['pass_sha256'] != hashlib.sha256(raw_pass).hexdigest()
                or not isinstance(value['post_status_sha256'], str)
                or not DIGEST.fullmatch(value['post_status_sha256'])):
            raise ValueError('complete_cohort_completion_invalid')
        signature = value.pop('hmac_sha256')
        key = _load_desktop_status_key(Path(directory), 'complete_cohort_key_invalid')
        expected = hmac.new(key, _canonical_json(value), hashlib.sha256).hexdigest()
        if not isinstance(signature, str) or not hmac.compare_digest(signature, expected):
            raise ValueError('complete_cohort_completion_signature_invalid')
        admitted = datetime.fromisoformat(value['admitted_at'].replace('Z', '+00:00'))
        prepared = datetime.fromisoformat(json.loads(raw_pass)['completed_at'].replace('Z', '+00:00'))
        if (admitted.tzinfo is None or prepared.tzinfo is None or admitted < prepared
                or admitted > (now or datetime.now(timezone.utc)) + timedelta(minutes=5)):
            raise ValueError('complete_cohort_admission_time_invalid')
        return value
    except (UnicodeError, json.JSONDecodeError, TypeError, KeyError, AttributeError) as error:
        raise ValueError('complete_cohort_completion_invalid') from error


def write_completion(path, post_hashes, directory):
    from tools.market_publication_lock import market_publication_lock
    with market_publication_lock(Path(directory)):
        if projection_hashes(directory) != post_hashes:
            raise ValueError('complete_cohort_post_projection_changed')
        raw = _read_regular(Path(path), 32768)
        if raw is None:
            raise ValueError('complete_cohort_audit_unreadable')
        marker = completion_path(path)
        if marker.exists():
            return read_completion(path, raw, directory)
        body = dict(schema=COMPLETION_SCHEMA, pass_sha256=hashlib.sha256(raw).hexdigest(),
                    post_status_sha256=post_hashes['desktop_status_sha256'],
                    admitted_at=utc_now().isoformat(timespec='microseconds'))
        key = _load_desktop_status_key(Path(directory), 'complete_cohort_key_invalid')
        signature = hmac.new(key, _canonical_json(body), hashlib.sha256).hexdigest()
        _write_atomic(marker, _canonical_json(dict(body, hmac_sha256=signature)))
        return body


def read_pass(path, directory=SNAPSHOT_DIRECTORY, now=None, *, admitted_before=None):
    raw = _read_regular(Path(path), 32768)
    if raw is None:
        raise ValueError('complete_cohort_audit_unreadable')
    try:
        signed = json.loads(raw)
        if not isinstance(signed, dict) or set(signed) != PASS_KEYS | {'hmac_sha256'}:
            raise ValueError('complete_cohort_audit_shape_invalid')
        signature = signed.pop('hmac_sha256')
        validate_pass(signed, now)
        key = _load_desktop_status_key(Path(directory), 'complete_cohort_key_invalid')
        expected = hmac.new(key, _canonical_json(signed), hashlib.sha256).hexdigest()
        if not isinstance(signature, str) or not hmac.compare_digest(signature, expected):
            raise ValueError('complete_cohort_audit_signature_invalid')
        if _preparing_pass.get() != str(Path(path).resolve()):
            completion = read_completion(path, raw, directory, now)
            if admitted_before is not None:
                admitted = datetime.fromisoformat(completion['admitted_at'].replace('Z', '+00:00'))
                if admitted_before.tzinfo is None or admitted >= admitted_before:
                    raise ValueError('complete_cohort_not_yet_admitted')
        elif admitted_before is not None:
            # A historical batch can never inherit a still-preparing scope.
            raise ValueError('complete_cohort_not_yet_admitted')
        # A signed projection proves the initial readback, not permission to
        # ignore subsequent changes to the bound database/route evidence.
        from tools.audit_monitoring_rollout_cohort import audit_retry_chain_cohort
        current = audit_retry_chain_cohort(signed['cohort_id'], signed['batch_ids'])
        if any(current.get(k) != signed[k] for k in ('status', 'trade_date', 'evidence_digest',
                                                    'route_count', 'receipt_count')):
            raise ValueError('complete_cohort_evidence_changed')
        ids, error = _load_authorized_ui_ids()
        if error:
            raise ValueError(error)
        with closing(sqlite3.connect(RUNTIME_DB.resolve().as_uri() + '?mode=ro', uri=True)) as connection:
            connection.execute('PRAGMA query_only=ON')
            points = read_binding_points(connection, {signed['cohort_id']: signed['batch_ids']}, ids)
        if values_digest(points) != signed['market_values_digest']:
            raise ValueError('complete_cohort_market_values_changed')
        if source_values_digest(signed['cohort_id'], signed['batch_ids']) != signed['source_values_digest']:
            raise ValueError('complete_cohort_source_values_changed')
        return signed
    except (UnicodeError, json.JSONDecodeError, TypeError) as error:
        raise ValueError('complete_cohort_audit_invalid') from error


def finalize(outcome, audit, now, *, directory=SNAPSHOT_DIRECTORY):
    """Publish first, independently compare every price, then sign admission."""
    from tools.audit_monitoring_rollout_cohort import AUDIT_DIRECTORY
    from tools.run_authorized_after_close_monitoring import (
        publish_desktop_monitoring_market, publish_desktop_monitoring_status,
    )
    from tools.resolve_authorized_monitoring_schedule import resolve
    from tools.historical_monitoring_scope import rollout_for_scope
    result = dict(outcome)
    provisional = False
    try:
        if audit.get('status') != 'pass' or audit.get('trade_date') != utc_now().astimezone(timezone(timedelta(hours=8))).strftime('%Y%m%d'):
            raise ValueError('complete_cohort_current_audit_required')
        points = stage_binding(audit['cohort_id'], audit['batch_ids'], directory=directory)
        hashes_before = None
        publish_desktop_monitoring_market(result)
        publish_desktop_monitoring_status(result)
        if result.get('desktop_market_snapshot') != 'written' or result.get('desktop_status_snapshot') != 'written':
            raise ValueError('complete_cohort_projection_unavailable')
        hashes_before = projection_hashes(directory)
        scope = resolve()
        if scope.get('status') != 'ready':
            raise ValueError('complete_cohort_predecessor_unavailable')
        from tools.run_monitoring_rollout_cohort import load_plan
        plan, plan_error = load_plan()
        if plan_error or plan is None or audit['cohort_id'] not in plan:
            raise ValueError('complete_cohort_plan_invalid')
        expected_post_codes = list(scope['active_codes']) + [
            code for code in plan[audit['cohort_id']] if code not in scope['active_codes']]
        ids = frozenset(p['canonicalId'] for p in points)
        expected = {p['canonicalId']: (p['dataDate'], p['close'], p['previousClose']) for p in points}
        verify_desktop_status_envelope(Path(directory) / 'monitoring-status.envelope.json', audit['trade_date'],
            now=utc_now(), required_ids=ids, expected_rollout=rollout_for_scope(tuple(scope['active_codes'])))
        verify_desktop_market_envelope(Path(directory) / 'monitoring-market.envelope.json', audit['trade_date'],
                                      expected, now=utc_now(), required_ids=ids)
        if hashes_before != projection_hashes(directory):
            raise ValueError('complete_cohort_projection_changed')
        body = dict(audit, schema=PASS_SCHEMA, market_values_digest=values_digest(points),
                    source_values_digest=source_values_digest(audit['cohort_id'], audit['batch_ids']),
                    **hashes_before)
        # The audit's caller time is a task start time, not activation time.
        body['completed_at'] = utc_now().isoformat(timespec='microseconds')
        path = write_pass(body, AUDIT_DIRECTORY, directory)
        token = _preparing_pass.set(str(path.resolve()))
        try:
            provisional = True
            publish_desktop_monitoring_status(result)
            if result.get('desktop_status_snapshot') != 'written':
                raise ValueError('complete_cohort_post_admission_unavailable')
            admitted = resolve()
            if admitted.get('status') != 'ready' or admitted.get('active_codes') != expected_post_codes:
                raise ValueError('complete_cohort_post_admission_unavailable')
            post_hashes = projection_hashes(directory)
            verify_desktop_status_envelope(Path(directory) / 'monitoring-status.envelope.json', audit['trade_date'],
                now=utc_now(), required_ids=ids, expected_rollout=rollout_for_scope(tuple(admitted['active_codes'])))
            verify_desktop_market_envelope(Path(directory) / 'monitoring-market.envelope.json', audit['trade_date'],
                                          expected, now=utc_now(), required_ids=ids)
            completion = write_completion(path, post_hashes, directory)
        finally:
            _preparing_pass.reset(token)
        result.update(status='success', success_count=audit['route_count'], fail_count=0,
                      cohort_audit_status='pass', cohort_audit_file=str(path),
                      cohort_desktop_value_audit='verified', cohort_admitted_at=completion['admitted_at'])
    except (ValueError, OSError, sqlite3.Error):
        result.update(status='blocked', error_code='cohort_desktop_value_audit_failed',
                      cohort_audit_status='not_published')
        # A failed provisional publication must not leave the UI advertising
        # its uncommitted scope. The context has already been reset above.
        if provisional:
            publish_desktop_monitoring_status(result)
    return result
