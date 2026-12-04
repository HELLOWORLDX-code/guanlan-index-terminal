"""Explicit single-date missing-price repair, using the existing guarded worker.

Default is read-only planning. Never changes schedules or advances cohorts.
Existing rows are skipped and fingerprinted; only a genuinely absent date may
be appended. Historical metric snapshots are reused, not re-downloaded.
"""
import argparse
from datetime import date, datetime, time, timezone, timedelta
import hashlib
import json
from pathlib import Path
import sqlite3
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from daily_valuation.service import DEFAULT_DB, read_rows, calendar_exchange
from daily_valuation.engine import iso_date
from tools.resolve_authorized_monitoring_schedule import resolve


def fingerprint(db, codes, excluded_date):
    digest = hashlib.sha256()
    count = 0
    for code in sorted(codes):
        for row in db.execute('SELECT * FROM index_daily WHERE code=? ORDER BY trade_date', (code,)):
            if iso_date(row['trade_date']) == excluded_date:
                continue
            digest.update(json.dumps(dict(row), sort_keys=True, ensure_ascii=False, allow_nan=False).encode())
            count += 1
    return {'rows': count, 'sha256': digest.hexdigest()}


def repair_mode(target, allow_today=False):
    """Use the real Shanghai clock; never disguise today's data as backfill."""
    day = date.fromisoformat(target)
    now = datetime.now(timezone(timedelta(hours=8)))
    if day.isoformat() != target or day > now.date():
        raise ValueError('historical_date_required')
    if day == now.date():
        if not allow_today:
            raise ValueError('historical_date_required')
        if now.time() < time(16, 10):
            raise ValueError('after_close_required')
        return 'manual'
    return 'manual-backfill'


def plan(db, target, schedule, allow_today=False):
    repair_mode(target, allow_today)
    codes = schedule.get('active_codes', [])
    if schedule.get('status') != 'ready' or not codes or len(codes) != len(set(codes)):
        raise ValueError('audited_scope_not_ready')
    # Validate every represented exchange before planning any writes. A missing
    # Shenzhen calendar cannot be replaced by Shanghai's open-day flag.
    for exchange in sorted({calendar_exchange(code) for code in codes}):
        calendar = db.execute('SELECT is_open FROM daily_research_calendar WHERE exchange=? AND calendar_date=?', (exchange, target)).fetchone()
        if calendar is None or calendar[0] != 1:
            raise ValueError('open_calendar_day_required')
    missing, existing = [], []
    for code in codes:
        days = {r['trade_date'] for r in read_rows(db, code)}
        (existing if target in days else missing).append(code)
    # Deliberately a small operator batch, not an all-catalogue backfill loop.
    if len(missing) > 5:
        raise ValueError('repair_batch_exceeds_five')
    return {'status': 'planned' if missing else 'already_complete', 'date': target,
            'missingCodes': missing, 'existingCodes': existing,
            'preservedHistory': fingerprint(db, codes, target)}


def repair_scope(code=None):
    if code is None:
        return resolve()
    # Explicit one-index personal-history work is separate from the automatic
    # cohort schedule. Require a source-admitted metric identity and revalidate
    # the existing entitlement; do not consult or manufacture a cohort audit
    # pass for an operator-requested single-index repair.
    from daily_valuation.metric_history_backfill import ROUTES, _history_admitted
    if '930903' in code:
        raise ValueError('personal_history_identity_not_admitted')
    if code in ROUTES:
        if not _history_admitted(code):
            raise ValueError('personal_history_identity_not_admitted')
        return {'status': 'ready', 'active_codes': [code], 'scope': 'explicit_personal_history'}
    # Price-only repair for an identity without a metric-history adapter may
    # use only the current audited monitoring schedule. This path never admits
    # metric fields or changes the explicit personal-history rules above.
    schedule = resolve()
    if schedule.get('status') == 'ready' and code in schedule.get('active_codes', []):
        return {'status': 'ready', 'active_codes': [code],
                'scope': 'explicit_audited_monitoring_history'}
    raise ValueError('personal_history_identity_not_admitted')


def execute(target, authorized=False, code=None, allow_today=False):
    # Current-day work is deliberately one explicit identity, never a cohort.
    if allow_today and not code:
        raise ValueError('explicit_identity_required')
    mode = repair_mode(target, allow_today)
    schedule = repair_scope(code)
    with sqlite3.connect(DEFAULT_DB.as_uri() + '?mode=ro', uri=True) as db:
        db.row_factory = sqlite3.Row
        result = plan(db, target, schedule, allow_today)
    result['scope'] = schedule.get('scope', 'audited_schedule')
    if not authorized or not result['missingCodes']:
        return result
    from guanlan_update_worker import DailyUpdateWorker
    # The worker owns license, token boundary, calendar, provider response,
    # identity/unit checks, write lease, and append-only transaction handling.
    outcome = DailyUpdateWorker().run_once(target.replace('-', ''), result['missingCodes'],
                                          mode=mode, retry_delay_minutes=None)
    result['worker'] = outcome
    with sqlite3.connect(DEFAULT_DB.as_uri() + '?mode=ro', uri=True) as db:
        db.row_factory = sqlite3.Row
        after = plan(db, target, schedule, allow_today)
    result['remainingCodes'] = after['missingCodes']
    result['originalHistoryUnchanged'] = result['preservedHistory'] == after['preservedHistory']
    if not result['originalHistoryUnchanged']:
        raise ValueError('original_history_changed')
    if outcome.get('status') != 'success' or after['missingCodes']:
        result['status'] = 'incomplete'
        return result
    from daily_valuation.sync import refresh_after_sync
    result['dailyProjection'] = refresh_after_sync(DEFAULT_DB, result['missingCodes'])
    result['status'] = 'repaired'
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--date', required=True, help='Date YYYY-MM-DD; historical by default')
    parser.add_argument('--allow-today-after-close', action='store_true', help='Explicit single-index current-day repair after 16:10 Shanghai time')
    parser.add_argument('--execute-personal-repair', action='store_true')
    parser.add_argument('--code', help='Optional exact source-admitted personal-history identity; does not change cohorts')
    args = parser.parse_args()
    try:
        result = execute(args.date, args.execute_personal_repair, args.code, args.allow_today_after_close)
    except (ValueError, OSError, sqlite3.Error):
        result = {'status': 'blocked', 'error': 'repair_preflight_or_storage_failed'}
    print(json.dumps(result, ensure_ascii=False))
    return 0 if result['status'] in {'planned', 'already_complete', 'repaired'} else 1


if __name__ == '__main__':
    raise SystemExit(main())
