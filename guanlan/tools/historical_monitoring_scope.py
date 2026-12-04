"""Read the admitted scope at batch start, without recursive first-five audit.

This is not execution authority. Its caller must still validate the entire
batch, first-five licence, receipt linkage and data-quality invariants.
"""
from datetime import datetime, timedelta, timezone

from tools import run_monitoring_rollout_cohort as rollout

FIRST_FIVE = ('000300.CSI', '000905.CSI', '000922.CSI', 'H30269.CSI', '399971.SZ')
CST = timezone(timedelta(hours=8))


def rollout_for_scope(codes: tuple[str, ...]) -> dict[str, object]:
    """Map an exact contiguous historical scope to desktop stage fields."""
    cohorts, error = rollout.load_plan()
    if cohorts is None:
        raise ValueError(error)
    accumulated = list(FIRST_FIVE)
    stages = ('mvp20', 'next60', 'next150', 'remaining69', '')
    for index in range(5):
        if tuple(accumulated) == codes:
            return dict(activeRouteCount=len(codes), completedCohortCount=index + 1,
                        nextStage=stages[index],
                        nextStageRouteCount=rollout.EXPECTED_COHORTS[index][1] if index < 4 else 0)
        if index < 4:
            accumulated.extend(c for c in cohorts[rollout.EXPECTED_COHORTS[index][0]] if c not in accumulated)
    raise ValueError('noncontiguous_scheduled_scope')


def scope_at_batch_start(started_at: str) -> tuple[tuple[str, ...], str]:
    try:
        started = datetime.fromisoformat(started_at.replace('Z', '+00:00'))
        # The local worker historically records naive China-local timestamps.
        if started.utcoffset() is None:
            started = started.replace(tzinfo=CST)
    except (ValueError, TypeError, AttributeError):
        return (), 'batch_start_invalid'
    verdict = rollout.verify_monitoring_300_scope()
    if verdict.license_status != 'tushare_entitled':
        return (), 'license_evidence_unverified'
    cohorts, error = rollout.load_plan()
    if cohorts is None:
        return (), error
    codes = list(FIRST_FIVE)
    for cohort_id, _ in rollout.EXPECTED_COHORTS:
        passed, _ = rollout.cohort_audit_pass(cohort_id, admitted_before=started)
        if not passed:
            break
        codes.extend(code for code in cohorts[cohort_id] if code not in codes)
    return tuple(codes), ''
