"""Bounded daily source refresh following a successful admitted price batch.

Reuses the hash-pinned daily-basic routes; never broadens beyond that admission,
modifies legacy observations or promotes source snapshots to point-in-time
evidence.
"""
from datetime import date, timedelta
from contextlib import closing
import hashlib
import json
import sqlite3
from pathlib import Path
from . import calendar_backfill as calendar
from . import metric_history_backfill as metrics
from .service import calendar_exchange

# Keep scheduling explicit.  Each route below is present in the hash-pinned
# index_dailybasic admission contract and has two independent full-history
# fetch receipts.  A newly added historical adapter route must not become
# scheduled merely by appearing in ``metrics.ROUTES``.
DAILY_SOURCE_ROUTES = frozenset({
    '000300.CSI', '000905.CSI',
})
RECOVERY_LOOKBACK_DAYS = 31


def _pending(db, code, day, reason):
    """Operational retry state only; never replaces source/history records."""
    with db:
        db.execute('''CREATE TABLE IF NOT EXISTS daily_research_source_pending (
            code TEXT NOT NULL, trade_date TEXT NOT NULL, reason TEXT NOT NULL,
            PRIMARY KEY(code, trade_date))''')
        db.execute('INSERT INTO daily_research_source_pending VALUES(?,?,?) '
                   'ON CONFLICT(code,trade_date) DO UPDATE SET reason=excluded.reason',
                   (code, str(day), reason))


def _clear_pending(db, code, day):
    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='daily_research_source_pending'").fetchone():
        with db:
            db.execute('DELETE FROM daily_research_source_pending WHERE code=? AND trade_date=?', (code, str(day)))


def _refresh_metric(db, code, target):
    if str(target) in metrics.read_snapshots(db, code):
        _clear_pending(db, code, target)
        return 'already_present'
    try:
        values = metrics.fetch(code, target, target, authorized=True)
        saved = metrics.save(db, values, code, target, target)
    except Exception:
        _pending(db, code, target, 'source_refresh_failed')
        raise
    if saved['missing_source_days']:
        _pending(db, code, target, 'pending_source')
        return 'pending_source'
    _clear_pending(db, code, target)
    return 'updated'


def _recover_one(db, code, target):
    """Retry one previously attempted date, only for today's admitted identity."""
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='daily_research_source_pending'").fetchone():
        return {'status': 'not_needed'}
    dates = db.execute('SELECT trade_date FROM daily_research_source_pending WHERE code=? AND trade_date<? ORDER BY trade_date',
                       (code, str(target))).fetchall()
    if not dates:
        return {'status': 'not_needed'}
    try:
        # An expired gap remains visible, but must not starve newer recoverable
        # days forever. Parse the whole queue before choosing a bounded retry;
        # malformed dates still fail closed rather than being silently dropped.
        queued = [date.fromisoformat(row[0]) for row in dates]
        cutoff = target - timedelta(days=RECOVERY_LOOKBACK_DAYS)
        eligible = [day for day in queued if day >= cutoff]
        if not eligible:
            return {'status': 'manual_backfill_required', 'trade_date': str(queued[0])}
        day = eligible[0]
        exchange = calendar_exchange(code)
        refresh_calendar_window(db, day, exchange)
        opened = db.execute('SELECT is_open FROM daily_research_calendar WHERE exchange=? AND calendar_date=?', (exchange, str(day))).fetchone()
        if not opened or opened[0] != 1:
            return {'status': 'failed', 'error_code': 'recovery_not_verified_trading_day'}
        status = _refresh_metric(db, code, day)
        remaining = db.execute('SELECT count(*) FROM daily_research_source_pending WHERE code=? AND trade_date<?', (code, str(target))).fetchone()[0]
        return {'status': status, 'trade_date': str(day), 'remaining_days': remaining}
    except sqlite3.Error:
        # A shared storage failure must stop the batch even during recovery.
        # The caller already handles this as an operational failure.
        raise
    except Exception:
        # Do not serialize exceptions from a provider.
        return {'status': 'failed', 'error_code': 'source_recovery_failed'}


def refresh_calendar_window(db, target, exchange='SSE'):
    """Close recent calendar gaps, including closed days, without inventing them.

    Bound recovery to 31 calendar days per invocation. Older history remains
    the explicit backfill workflow's responsibility. Split at New Year because
    the licensed calendar adapter accepts one calendar year per request.
    """
    previous = db.execute(
        'SELECT min(calendar_date) FROM daily_research_calendar WHERE exchange=? AND calendar_date<=?',
        (exchange, str(target)),
    ).fetchone()[0]
    # Inspect the recent window, not just the tail after MAX(date): an already
    # present later date is not evidence that all earlier calendar days exist.
    start = max(date.fromisoformat(previous), target - timedelta(days=30)) if previous else target
    pending_ranges = []
    while start <= target:
        end = min(target, date(start.year, 12, 31))
        rows = db.execute(
            'SELECT calendar_date,is_open,receipt_digest FROM daily_research_calendar WHERE exchange=? AND calendar_date BETWEEN ? AND ?',
            (exchange, str(start), str(end)),
        ).fetchall()
        # Existing data must pass receipt binding too; do not silently "repair"
        # conflicting or damaged evidence by replacing it with a new fetch.
        for day, opened, digest in rows:
            receipt = db.execute('SELECT payload FROM daily_research_calendar_receipt WHERE digest=?', (digest,)).fetchone()
            if not receipt or hashlib.sha256(receipt[0].encode()).hexdigest() != digest:
                raise ValueError('daily_calendar_receipt_invalid')
            body = json.loads(receipt[0])
            if body.get('api') != 'trade_cal' or body.get('exchange') != exchange or [day, opened] not in body.get('rows', []):
                raise ValueError('daily_calendar_receipt_mismatch')
        present = {day for day, _, _ in rows}
        cursor = start
        while cursor <= end:
            if str(cursor) in present:
                cursor += timedelta(days=1)
                continue
            missing_start = cursor
            while cursor <= end and str(cursor) not in present:
                cursor += timedelta(days=1)
            pending_ranges.append((missing_start, cursor - timedelta(days=1)))
        start = end + timedelta(days=1)
    # Validate every retained row first, then fetch only absent contiguous
    # spans. Existing rows and their original receipts are never replaced.
    for missing_start, missing_end in pending_ranges:
        values = calendar.fetch(exchange, missing_start, missing_end, authorized=True)
        calendar.save(db, values, exchange, missing_start, missing_end)


def refresh_day(database, codes, trade_date, *, authorized=False):
    if not authorized:
        raise ValueError('daily_source_authorization_required')
    target = date.fromisoformat(trade_date)
    if target > date.today():
        raise ValueError('daily_source_future_date')
    admitted = [code for code in dict.fromkeys(codes) if code in DAILY_SOURCE_ROUTES]
    if not admitted:
        return {'status':'not_applicable', 'indices':[]}
    # A mistyped path must never create an empty replacement research database.
    with closing(sqlite3.connect(Path(database).resolve().as_uri() + '?mode=rw', uri=True, timeout=15)) as db:
        exchange_rows = {}
        for exchange in sorted({calendar_exchange(code) for code in admitted}):
            refresh_calendar_window(db, target, exchange)
            row=db.execute('SELECT is_open,receipt_digest FROM daily_research_calendar WHERE exchange=? AND calendar_date=?',(exchange,str(target))).fetchone()
            if not row:
                raise ValueError('daily_calendar_row_missing')
            receipt=db.execute('SELECT payload FROM daily_research_calendar_receipt WHERE digest=?',(row[1],)).fetchone()
            if not receipt or hashlib.sha256(receipt[0].encode()).hexdigest()!=row[1]:
                raise ValueError('daily_calendar_receipt_invalid')
            body=json.loads(receipt[0])
            if body.get('api')!='trade_cal' or body.get('exchange')!=exchange or [str(target),row[0]] not in body.get('rows',[]):
                raise ValueError('daily_calendar_receipt_mismatch')
            exchange_rows[exchange] = row
        if not any(row[0] == 1 for row in exchange_rows.values()):
            return {'status':'non_trading_day','indices':[]}
        result=[]
        for code in admitted:
            if exchange_rows[calendar_exchange(code)][0] != 1:
                result.append({'code': code, 'status': 'non_trading_day'})
                continue
            try:
                status = _refresh_metric(db, code, target)
            except sqlite3.Error:
                # A broken shared database is not an isolated provider failure.
                # Stop rather than claiming subsequent writes can be trusted.
                raise
            except Exception:
                # _refresh_metric has already retained a pending retry for this
                # identity. One provider failure must not starve later indices.
                # Never include provider exception text (which may carry secrets).
                result.append({'code': code, 'status': 'failed',
                               'error_code': 'source_refresh_failed'})
                continue
            entry = {'code': code, 'status': status}
            if status in {'updated', 'already_present'}:
                entry['recovery'] = _recover_one(db, code, target)
            result.append(entry)
        overall = ('failed' if any(r['status']=='failed' for r in result) else
                   'pending_source' if any(r['status']=='pending_source' for r in result) else 'complete')
        if overall == 'complete' and any(
            r.get('recovery', {}).get('status', 'not_needed') not in
                {'not_needed', 'updated', 'already_present'} or
            r.get('recovery', {}).get('remaining_days', 0) != 0
            for r in result
        ):
            overall = 'partial'
        return {'status':overall,
                'trade_date':str(target),'indices':result,'basis':'source_snapshot_not_pit'}
