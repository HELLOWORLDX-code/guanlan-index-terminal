"""Recover one recent, previously attempted metric gap after today's success.

No price replay, no new route admission, no overwrite of even partial metrics.
The ordinary monitor rechecks the current licence and accepted price receipt.
"""
from contextlib import closing
from datetime import date, timedelta
from pathlib import Path
import sqlite3

from basic_metrics_monitor import BasicMetricsMonitor, admitted_metric_codes

LOOKBACK_DAYS = 31
RETRYABLE = ('metrics_source_exception', 'metrics_source_rejected',
             'metrics_target_row_missing', 'metrics_response_too_large',
             'metrics_response_schema_invalid')


def plan(database, active_codes, target):
    """Read only: a failed metric attempt plus accepted same-day price is required."""
    configured, error = admitted_metric_codes()
    if error:
        return {'status': 'restricted', 'error_code': 'metric_recovery_admission_invalid'}
    codes = sorted(set(active_codes).intersection(configured))
    if not codes:
        return {'status': 'not_needed'}
    today = date.fromisoformat(target)
    first = (today - timedelta(days=LOOKBACK_DAYS)).strftime('%Y%m%d')
    last = today.strftime('%Y%m%d')
    with closing(sqlite3.connect(Path(database).resolve().as_uri()+'?mode=ro', uri=True)) as db:
        db.execute('PRAGMA query_only=ON')
        markers = ','.join('?' for _ in codes)
        reasons = ','.join('?' for _ in RETRYABLE)
        rows = db.execute(f'''
            SELECT DISTINCT m.code,m.target_trade_date
            FROM metrics_update_items m
            JOIN metrics_update_batches mb ON mb.batch_id=m.batch_id
                AND mb.target_trade_date=m.target_trade_date
            JOIN index_daily d ON d.code=m.code AND d.trade_date=m.target_trade_date
            JOIN source_receipt r ON r.response_digest=d.receipt_digest AND r.batch_id=d.batch_id
                AND r.canonical_code=d.code AND r.provider_code=d.provider_code
                AND r.target_trade_date=d.trade_date AND r.actual_data_date=d.trade_date
            JOIN daily_update_items pi ON pi.batch_id=d.batch_id AND pi.code=d.code
                AND pi.target_trade_date=d.trade_date AND pi.receipt_digest=d.receipt_digest
            JOIN daily_update_batches pb ON pb.batch_id=d.batch_id
            WHERE m.code IN ({markers}) AND m.target_trade_date>=? AND m.target_trade_date<?
                AND m.status='restricted' AND m.error_code IN ({reasons})
                AND mb.status='restricted' AND mb.fail_count>0
                AND d.quality_status='accepted' AND d.canonical_code=d.code AND d.variant='PR'
                AND r.status='accepted' AND r.api_or_file='index_daily' AND r.variant='PR'
                AND pi.status='updated' AND pb.status='success'
                AND NOT EXISTS(SELECT 1 FROM index_metrics_daily x WHERE x.code=m.code AND x.trade_date=m.target_trade_date)
            ORDER BY m.target_trade_date,m.code LIMIT 1
        ''', (*codes,first,last,*RETRYABLE)).fetchall()
    if not rows:
        return {'status': 'not_needed'}
    code, compact = rows[0]
    day = date.fromisoformat(compact[:4]+'-'+compact[4:6]+'-'+compact[6:])
    return {'status': 'planned', 'code': code, 'trade_date': day.isoformat()}


def recover(outcome, database, active_codes, target, *, monitor=None, refresher=None):
    """One attempt, no waiting; failure is separate from today's successful data."""
    if outcome.get('status') != 'success' or outcome.get('basic_metrics_monitoring') != 'success':
        return outcome
    result = dict(outcome)
    try:
        pending = plan(database, active_codes, target)
        if pending['status'] != 'planned':
            result['basic_metrics_recovery'] = pending
            return result
        code, day = pending['code'], pending['trade_date']
        runner = monitor if monitor is not None else BasicMetricsMonitor(db_path=Path(database))
        response = runner.run_once(day.replace('-',''), [code], mode='scheduled')
        if (not isinstance(response,dict) or response.get('status')!='success'
                or response.get('success_count')!=1 or response.get('fail_count')!=0):
            result['basic_metrics_recovery'] = {**pending,'status':'pending'}
            return result
        # Persist the handoff before calendar/network work. If that phase fails,
        # the next ordinary source refresh can retry even though metrics now exist.
        from daily_valuation.source_refresh import _pending
        with closing(sqlite3.connect(Path(database).resolve().as_uri()+'?mode=rw', uri=True)) as db:
            _pending(db, code, day, 'recovered_metrics_source_pending')
        if refresher is None:
            from daily_valuation.source_refresh import refresh_day
            refresher = refresh_day
        refreshed = refresher(database,[code],day,authorized=True)
        items = refreshed.get('indices') if isinstance(refreshed,dict) else None
        complete = (isinstance(refreshed,dict) and refreshed.get('status')=='complete'
                    and refreshed.get('trade_date')==day and isinstance(items,list) and len(items)==1
                    and isinstance(items[0],dict) and items[0].get('code')==code
                    and items[0].get('status') in {'updated','already_present'})
        if complete and 'recovery' in items[0]:
            older = items[0]['recovery']
            complete = (isinstance(older,dict) and older.get('status') in {'not_needed','updated','already_present'}
                        and older.get('remaining_days',0)==0)
        result['basic_metrics_recovery'] = {**pending,'status':'complete' if complete else 'pending'}
    except Exception:
        result['basic_metrics_recovery'] = {'status':'failed','error_code':'metric_recovery_failed'}
    return result
