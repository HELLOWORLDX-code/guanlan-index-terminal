"""Resume a same-day audited MVP20 receipt publication; no source or task runs.

Default is read-only. Batch provenance is loaded from the authenticated execution
binding, never assembled by selecting successful database rows.
"""
import argparse
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from desktop_monitoring_snapshot import SNAPSHOT_DIRECTORY
from tools.audit_first5_monitoring_e2e import _load_desktop_status_key
from tools.audit_first5_monitoring_batch import latest_scheduled_batch_id
from tools.retry_market_binding import load_binding, COHORT
from tools.audit_retry_cohort import audit_retry_cohort
from tools.retry_cohort_receipt import write_pass_receipt
from tools.run_monitoring_rollout_cohort import AUDIT_DIRECTORY, cohort_audit_pass
from tools.resolve_authorized_monitoring_schedule import resolve
from tools.run_authorized_after_close_monitoring import publish_desktop_monitoring_status
from tools.finalize_retry_cohort import verify_admitted_desktop


def resume(execute=False):
    today = datetime.now(timezone(timedelta(hours=8))).strftime('%Y%m%d')
    passed, day = cohort_audit_pass(COHORT)
    if passed:
        result = {'status': 'already_admitted', 'tradeDate': day, 'schedule': resolve()}
        return publish_admitted(result, today) if execute and day == today else result
    key = _load_desktop_status_key(SNAPSHOT_DIRECTORY, 'retry_binding_key_unavailable')
    binding = load_binding(SNAPSHOT_DIRECTORY, key)
    if binding is None:
        raise ValueError('execution_binding_missing')
    first = latest_scheduled_batch_id(today)
    if first is None:
        raise ValueError('scheduled_first5_batch_missing')
    audit = audit_retry_cohort(first, binding['batch_ids'])
    if audit['status'] != 'pass' or audit['trade_date'] != today:
        return {'status': 'blocked', 'errorCode': audit['error_code'] or 'current_audit_required'}
    result = {'status': 'ready', 'tradeDate': today, 'routeCount': audit['route_count'],
              'receiptCount': audit['receipt_count'], 'batchIds': audit['batch_ids']}
    if not execute:
        return result
    # Writer checks that the exact audited snapshots have not changed, then
    # signs the complete pass. A later UI publication failure is not rollback.
    path = write_pass_receipt(audit, AUDIT_DIRECTORY, snapshot_directory=SNAPSHOT_DIRECTORY)
    result.update(status='admitted_projection_pending', receiptFile=str(path))
    return publish_admitted(result, today)


def publish_admitted(result, today):
    try:
        publication = publish_desktop_monitoring_status({})
        if publication.get('desktop_status_snapshot') != 'written':
            raise ValueError('projection_unavailable')
        verify_admitted_desktop(today)
        schedule = resolve()
        if schedule.get('status') != 'ready' or COHORT not in schedule.get('completed_cohorts', []):
            raise ValueError('admission_readback_failed')
        result.update(status='admitted', activeRouteCount=schedule['active_route_count'])
    except (OSError, ValueError):
        result['status'] = 'admitted_projection_pending'
        result['errorCode'] = 'admitted_desktop_refresh_failed'
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--execute', action='store_true')
    args = parser.parse_args()
    try:
        result = resume(args.execute)
    except (ValueError, OSError):
        result = {'status': 'blocked', 'errorCode': 'admission_preflight_failed'}
    print(json.dumps(result, ensure_ascii=True))
    return 0 if result['status'] in {'ready','admitted','already_admitted'} else 1


if __name__ == '__main__':
    raise SystemExit(main())
