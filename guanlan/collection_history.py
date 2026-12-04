"""Offline-only bounded history planning. No provider, DB or credential imports.

An occupied slot is not declared accepted: it simply cannot be overwritten by
this append-only collector. Execution rechecks selected missing slots through
the complete receipt reader. A plan never claims historical completeness.
"""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Mapping

from collection_lane import Attempt, Policy, Rejected, UTC8, check_codes, check_history_window


def select_history_day(policy: Policy, now: datetime, open_days: tuple[str, ...],
                       occupied: frozenset[tuple[str, str]], attempts: Mapping[tuple[str, str], Attempt],
                       requested_codes: tuple[str, ...] | None = None) -> dict:
    """Pick least-attempted gaps, then their largest daily group, then oldest.

    Calendar/provenance validation belongs to the installed original reader;
    this function checks the resulting exact date universe and scope again.
    Group size counts only eligible, unoccupied, non-held pairs at the global
    minimum attempt count. This repairs broad missed days before equally new
    singleton gaps, without promoting repeatedly empty slots over untried ones.
    The executor's unchanged request/time budget still bounds actual work.
    """
    codes = policy.owned_codes if requested_codes is None else requested_codes
    check_codes(codes)
    if not codes or not set(codes) <= set(policy.owned_codes):
        raise Rejected("collection_history_scope_invalid")
    if not policy.history_enabled:
        return {"status": "disabled"}
    if now.tzinfo is None:
        raise Rejected("collection_history_clock_invalid")
    as_of = now.astimezone(UTC8).strftime("%Y%m%d")
    # Check the close window even when the local calendar has no open days.
    check_history_window(now, (now.astimezone(UTC8).date() - timedelta(days=1)).strftime("%Y%m%d"), as_of)
    if len(open_days) > 31 or len(set(open_days)) != len(open_days):
        raise Rejected("collection_history_calendar_invalid")
    for day in open_days:
        check_history_window(now, day, as_of)
    days = set(open_days)
    scope = set(codes)
    if (not isinstance(occupied, frozenset) or any(code not in scope or day not in days for code, day in occupied)
            or any(code not in scope or day not in days for code, day in attempts)):
        raise Rejected("collection_history_metadata_scope_invalid")
    holds = dict(policy.quarantined)
    queue = []
    cooldown = 0
    for day in sorted(days):
        for code in codes:
            if code in holds or (code, day) in occupied:
                continue
            prior = attempts.get((code, day), Attempt())
            if (not isinstance(prior, Attempt) or type(prior.count) is not int or prior.count < 0
                    or any(t is not None and t.tzinfo is None for t in (prior.last_attempt_at, prior.next_attempt_at))
                    or (prior.last_attempt_at is not None and prior.last_attempt_at > now)):
                raise Rejected("collection_history_attempt_invalid")
            if prior.next_attempt_at is not None and now < prior.next_attempt_at:
                cooldown += 1
                continue
            queue.append((prior.count, day, code))
    summary = {"as_of_trade_date": as_of, "window_start": (now.astimezone(UTC8).date() - timedelta(days=31)).strftime("%Y%m%d"),
               "calendar_open_days": len(days), "owned_route_count": len(policy.owned_codes),
               "selected_route_count": len(codes), "occupied_pairs": len(occupied), "cooldown_pairs": cooldown,
               "held_route_count": sum(code in holds for code in codes), "history_complete": False}
    if not queue:
        return {**summary, "status": "deferred" if cooldown else "no_collectable_gaps"}
    least = min(count for count, _, _ in queue)
    groups = {}
    for count, day, code in queue:
        if count == least:
            groups.setdefault(day, set()).add(code)
    target = min(groups, key=lambda day: (-len(groups[day]), day))
    selected = groups[target]
    return {**summary, "status": "ready", "target_trade_date": target,
            "requested_codes": tuple(code for code in codes if code in selected),
            "selection_policy": "least_attempted_then_largest_day_then_oldest"}
