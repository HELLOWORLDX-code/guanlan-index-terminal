"""Attach runtime cache publication to real scheduled CLI exits, not mock workers."""
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

SOURCE_STATES = ('desktop_history_coverage_snapshot', 'desktop_catalog_history_snapshot',
                 'desktop_metric_coverage_snapshot')


def synchronize_runtime_history(outcome, publisher=None, renew_catalog=None, recoverer=None):
    # Repair only a previously admitted local generation. This precedes all
    # resolver/export early exits and cannot call a producer or data provider.
    try:
        if recoverer is None:
            from tools.publish_desktop_runtime_history import recover_pending
            recoverer = recover_pending
        recovery = recoverer()
        if not isinstance(recovery, dict) or recovery.get('status') not in {'not_needed', 'recovered', 'unavailable', 'locked'}:
            raise ValueError('runtime_recovery_result_invalid')
        status = recovery['status']
        outcome['desktop_runtime_history_recovery_status'] = status
        if status not in {'not_needed', 'recovered'}:
            outcome['desktop_runtime_history_recovery_error_code'] = 'runtime_history_recovery_' + status
            return False
        if (type(recovery.get('targetCount')) is not int or recovery['targetCount'] != 2
                or type(recovery.get('fileCount')) is not int or recovery['fileCount'] != 12
                or type(recovery.get('updatedFileCount')) is not int or not 0 <= recovery['updatedFileCount'] <= 24
                or recovery.get('action') not in {'none', 'confirmed_new', 'forward', 'rollback'}
                or status == 'not_needed' and (recovery['action'] != 'none' or recovery['updatedFileCount'] != 0)
                or status == 'recovered' and recovery['action'] == 'none'
                or recovery['action'] == 'confirmed_new' and recovery['updatedFileCount'] != 0):
            raise ValueError('runtime_recovery_scope_invalid')
        outcome['desktop_runtime_history_recovery_action'] = recovery['action']
        outcome['desktop_runtime_history_recovery_updated_file_count'] = recovery['updatedFileCount']
    except Exception:
        outcome.update(desktop_runtime_history_recovery_status='unavailable',
                       desktop_runtime_history_recovery_error_code='runtime_history_recovery_failed')
        return False
    # Resolver-only and early restricted runs did not produce retained caches.
    if not any(key in outcome for key in SOURCE_STATES):
        return True
    if any(outcome.get(key) != 'written' for key in SOURCE_STATES):
        outcome.update(desktop_runtime_history_status='unavailable',
                       desktop_runtime_history_error_code='retained_exports_incomplete')
        return False
    try:
        # The unchanged identity catalogue has its own expiry. Renew only via
        # its existing hash/route/SQLite identity reconciliation, never by
        # editing a date field or the source licence evidence.
        if renew_catalog is None:
            from tools.refresh_desktop_catalog_snapshot import refresh
            renew_catalog = refresh
        renewal = renew_catalog(effective_days=14, apply=True)
        if not isinstance(renewal, dict) or renewal.get('status') != 'refreshed' or renewal.get('catalogIdentityCount') != 300 or renewal.get('monitoringRouteCount') != 299:
            raise ValueError('catalogue_reconciliation_failed')
        if publisher is None:
            from tools.publish_desktop_runtime_history import publish
            publisher = publish
        result = publisher()
        if not isinstance(result, dict):
            raise ValueError('runtime_publish_result_invalid')
        status = result.get('status')
        if status not in {'written','not_needed','unavailable','locked'}:
            raise ValueError('runtime_publish_status_invalid')
        outcome['desktop_runtime_history_status'] = status
        if status in {'written','not_needed'}:
            if type(result.get('targetCount')) is not int or result['targetCount'] != 2 or type(result.get('fileCount')) is not int or result['fileCount'] != 12:
                raise ValueError('runtime_publish_scope_incomplete')
            outcome['desktop_runtime_history_target_count'] = 2
            outcome['desktop_runtime_history_file_count'] = 12
            return True
        outcome['desktop_runtime_history_error_code'] = 'runtime_history_publish_'+status
        return False
    except Exception:
        # Only fixed operator codes may cross the scheduled receipt boundary.
        outcome.update(desktop_runtime_history_status='unavailable',
                       desktop_runtime_history_error_code='runtime_history_publish_failed')
        return False
