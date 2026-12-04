"""Close the execution-bound retry path without starting any data task."""
from desktop_monitoring_snapshot import SNAPSHOT_DIRECTORY, _load_authorized_ui_ids
from tools.audit_monitoring_rollout_cohort import AUDIT_DIRECTORY
from tools.audit_retry_cohort import audit_retry_cohort
from tools.retry_cohort_receipt import write_pass_receipt
from tools.retry_market_binding import COHORT, validate_binding
from tools.run_authorized_after_close_monitoring import publish_desktop_monitoring_market, publish_desktop_monitoring_status
from tools.historical_monitoring_scope import FIRST_FIVE, rollout_for_scope
from tools.run_monitoring_rollout_cohort import load_plan
from tools.audit_first5_monitoring_e2e import verify_desktop_status_envelope


def verify_admitted_desktop(trade_date):
    """Read back the authenticated projection; a successful file write is insufficient."""
    plan, error = load_plan()
    if error or plan is None:
        raise ValueError(error or 'cohort_plan_invalid')
    codes = list(FIRST_FIVE)
    codes.extend(code for code in plan[COHORT] if code not in codes)
    ids, error = _load_authorized_ui_ids()
    if error or not set(codes).issubset(ids) or len({ids[c] for c in codes}) != len(codes):
        raise ValueError(error or 'desktop_identity_invalid')
    verify_desktop_status_envelope(
        SNAPSHOT_DIRECTORY / 'monitoring-status.envelope.json', trade_date,
        required_ids=frozenset(ids[c] for c in codes), expected_rollout=rollout_for_scope(tuple(codes)))


def finalize_retry_cohort(outcome, first5_batch_id, trade_date):
    outcome['cohort_audit_status'] = 'not_attempted'
    receipt_published = False
    try:
        batches = outcome.get('retry_batch_ids')
        validate_binding({'cohort_id': outcome.get('cohort_id'), 'batch_ids': batches})
        # Persist validated provenance before status publication uses it.
        publish_desktop_monitoring_market(outcome)
        publish_desktop_monitoring_status(outcome)
        if outcome.get('status') != 'success' or outcome.get('fail_count') != 0:
            return outcome
        if outcome.get('batch_id') != batches[-1]:
            raise ValueError('retry_execution_last_batch_mismatch')
        if (outcome.get('desktop_market_snapshot') != 'written'
                or outcome.get('desktop_status_snapshot') != 'written'):
            raise ValueError('cohort_projection_unavailable')
        audit = audit_retry_cohort(first5_batch_id, batches)
        outcome['cohort_audit_status'] = audit['status']
        outcome['cohort_audit_error_code'] = audit['error_code']
        if audit['status'] != 'pass':
            raise ValueError('cohort_audit_failed')
        if audit['trade_date'] != trade_date or audit['batch_ids'] != [first5_batch_id] + batches:
            raise ValueError('retry_audit_execution_mismatch')
        target = write_pass_receipt(audit, AUDIT_DIRECTORY, snapshot_directory=SNAPSHOT_DIRECTORY)
        receipt_published = True
        outcome['cohort_audit_file'] = str(target)
        outcome['cohort_established_route_count'] = 4
        outcome['cohort_expansion_route_count'] = 16
        outcome['cohort_audited_route_count'] = 20
        # The pre-admission snapshot is the evidence signed by the receipt.
        # Only AFTER publication may the desktop expose the expanded schedule.
        # Keep that immutable evidence intact; refresh the live projection.
        outcome['cohort_rollout_projection'] = 'pending'
        outcome['desktop_status_snapshot'] = 'pending'
        publish_desktop_monitoring_status(outcome)
        if outcome.get('desktop_status_snapshot') != 'written':
            raise ValueError('post_admission_projection_unavailable')
        verify_admitted_desktop(trade_date)
        outcome['cohort_rollout_projection'] = 'written'
    except (ValueError, OSError):
        outcome['status'] = 'blocked'
        outcome['error_code'] = ('cohort_admitted_desktop_refresh_failed' if receipt_published
                                 else 'cohort_retry_finalization_failed')
        if receipt_published:
            outcome['cohort_rollout_projection'] = 'unavailable'
        elif outcome.get('cohort_audit_status') == 'pass':
            outcome['cohort_audit_status'] = 'not_published'
    return outcome
