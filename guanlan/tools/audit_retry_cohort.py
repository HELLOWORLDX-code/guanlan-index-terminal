"""Read-only MVP20 retry audit. No task execution or audit-file publication."""
import hashlib
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from desktop_monitoring_snapshot import SNAPSHOT_DIRECTORY, _load_authorized_ui_ids
from tools.audit_monitoring_rollout_cohort import (
    DATABASE, FIRST_FIVE, _canonical, _read_batch, _validate_partition,
    load_plan, verify_monitoring_300_scope,
)
from tools.audit_first5_monitoring_e2e import (
    verify_desktop_market_envelope, verify_desktop_status_envelope,
)
from tools.monitoring_retry_chain import validate_chain
from tools.retry_market_binding import COHORT, UUID, validate_binding


def audit_retry_cohort(first5_batch_id, retry_batch_ids, *, database=DATABASE,
                       directory=SNAPSHOT_DIRECTORY, now=None):
    checked_at = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    result = dict(schema='guanlan-monitoring-cohort-audit-v4', cohort_id=COHORT,
                  batch_ids=[], trade_date='00000000', status='fail', error_code='', exit_code=1,
                  completed_at=checked_at.isoformat(timespec='seconds').replace('+00:00', 'Z'),
                  monitoring_only=True, formal_valuation='disabled', route_count=20,
                  receipt_count=0, evidence_digest='', desktop_status_sha256='', desktop_market_sha256='')
    try:
        validate_binding({'cohort_id': COHORT, 'batch_ids': retry_batch_ids})
        if (not isinstance(first5_batch_id, str) or not UUID.fullmatch(first5_batch_id)
                or first5_batch_id in retry_batch_ids):
            raise ValueError('cohort_partition_invalid')
        result['batch_ids'] = [first5_batch_id] + list(retry_batch_ids)
        plan, error = load_plan()
        if error or plan is None or COHORT not in plan:
            raise ValueError(error or 'cohort_plan_invalid')
        if verify_monitoring_300_scope(checked_at).license_status != 'tushare_entitled':
            raise ValueError('license_evidence_unverified')
        codes = plan[COHORT]
        established = set(codes) & set(FIRST_FIVE)
        expansion = [code for code in codes if code not in established]
        if len(codes) != 20 or len(set(codes)) != 20 or len(established) != 4 or len(expansion) != 16:
            raise ValueError('cohort_partition_invalid')
        ids, error = _load_authorized_ui_ids()
        if error or any(code not in ids for code in codes) or len({ids[code] for code in codes}) != 20:
            raise ValueError(error or 'desktop_market_database_identity_invalid')
        connection = sqlite3.connect(f'file:{Path(database).resolve().as_posix()}?mode=ro', uri=True)
        try:
            connection.execute('PRAGMA query_only=ON')
            connection.execute('BEGIN')
            rows, error = _read_batch(connection, first5_batch_id)
            if error:
                raise ValueError(error)
            error, day, first_rows = _validate_partition(rows, list(FIRST_FIVE), 'scheduled')
            if error:
                raise ValueError(error)
            chain = validate_chain(connection, retry_batch_ids, expansion, f'monitoring-{COHORT}-expansion')
            if chain['status'] != 'pass':
                raise ValueError(chain['error_code'])
            if chain['trade_date'] != day:
                raise ValueError('cohort_partition_trade_date_mismatch')
            result['trade_date'] = day
            receipts = [dict(row, batch_id=first5_batch_id) for row in first_rows
                        if row['canonical_code'] in established] + chain['receipt_rows']
            if len(receipts) != 20 or {row['canonical_code'] for row in receipts} != set(codes):
                raise ValueError('cohort_composite_route_set_mismatch')
            points = {}
            for receipt in receipts:
                code = receipt['canonical_code']
                points_for_code = connection.execute(
                    '''SELECT trade_date,close,prev_close FROM index_daily
                       WHERE canonical_code=? AND batch_id=? AND receipt_digest=?
                         AND trade_date=? AND quality_status='accepted' AND variant='PR' ''',
                    (code, receipt['batch_id'], receipt['receipt_digest'], day)).fetchall()
                if len(points_for_code) != 1:
                    raise ValueError('desktop_market_database_identity_invalid')
                points[ids[code]] = points_for_code[0]
        finally:
            connection.close()
        status_path = Path(directory) / 'monitoring-status.envelope.json'
        market_path = Path(directory) / 'monitoring-market.envelope.json'
        before = (status_path.read_bytes(), market_path.read_bytes())
        required = frozenset(points)
        verify_desktop_status_envelope(status_path, day, checked_at, required_ids=required)
        verify_desktop_market_envelope(market_path, day, points, checked_at, required_ids=required)
        if before != (status_path.read_bytes(), market_path.read_bytes()):
            raise ValueError('desktop_projection_changed_during_audit')
        result.update(status='pass', exit_code=0, receipt_count=20,
                      desktop_status_sha256=hashlib.sha256(before[0]).hexdigest(),
                      desktop_market_sha256=hashlib.sha256(before[1]).hexdigest())
        evidence = dict(batch_ids=result['batch_ids'], trade_date=day,
                        receipt_rows=sorted(receipts, key=lambda row: row['canonical_code']),
                        desktop_status_sha256=result['desktop_status_sha256'],
                        desktop_market_sha256=result['desktop_market_sha256'])
        result['evidence_digest'] = hashlib.sha256(_canonical(evidence)).hexdigest()
    except ValueError as error:
        # All ValueErrors above and in the validators are bounded internal codes.
        result['error_code'] = str(error)
    except (OSError, sqlite3.Error):
        result['error_code'] = 'cohort_retry_audit_input_unavailable'
    return result
