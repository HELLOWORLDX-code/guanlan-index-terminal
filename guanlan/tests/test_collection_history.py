from contextlib import ExitStack
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
import json
import sqlite3
import unittest
from unittest.mock import patch

import collection_lane as lane
from collection_history import select_history_day
from collection_progress import CheckpointStore
import production_adapters as adapters
from test_collection_lane import fixtures, NOW, DAY, CODES, MemoryAdapters
import test_collection_entries as entries

HIST = "20260907"


class HistoryPlanTests(unittest.TestCase):
    def setUp(self):
        self.policy, _, _ = fixtures()
        self.codes = CODES[1:4]
        self.days = ("20260904", HIST)

    def plan(self, *, occupied=frozenset(), attempts=None, days=None):
        return select_history_day(self.policy, NOW, days or self.days, occupied, attempts or {}, self.codes)

    def test_one_exact_oldest_day_only_not_current_and_bounded_codes(self):
        plan = self.plan()
        self.assertEqual(plan["target_trade_date"], "20260904")
        self.assertEqual(plan["requested_codes"], self.codes)
        self.assertFalse(plan["history_complete"])

    def test_empty_cooldown_and_untried_later_date_are_fair(self):
        attempts = {(c, "20260904"): lane.Attempt(1, NOW - timedelta(hours=2), NOW + timedelta(hours=22)) for c in self.codes}
        plan = self.plan(attempts=attempts)
        self.assertEqual(plan["target_trade_date"], HIST)
        self.assertEqual(plan["cooldown_pairs"], 3)
        # Even after cooldown, untried slots win over persistent empty ones.
        attempts = {k: replace(v, next_attempt_at=NOW - timedelta(seconds=1)) for k, v in attempts.items()}
        self.assertEqual(self.plan(attempts=attempts)["target_trade_date"], HIST)

    def test_held_and_occupied_rows_cannot_be_overwritten_or_claimed_accepted(self):
        self.policy, _, _ = fixtures(quarantined_codes={self.codes[0]: "definition_review"})
        occupied = frozenset((c, d) for c in self.codes[1:] for d in self.days)
        plan = self.plan(occupied=occupied)
        self.assertEqual(plan["status"], "no_collectable_gaps")
        self.assertEqual(plan["held_route_count"], 1)
        self.assertFalse(plan["history_complete"])

    def test_31_boundary_allowed_but_32_today_and_future_rejected(self):
        first = (NOW.astimezone(lane.UTC8).date() - timedelta(days=31)).strftime("%Y%m%d")
        self.assertEqual(self.plan(days=(first,))["target_trade_date"], first)
        old = (NOW.astimezone(lane.UTC8).date() - timedelta(days=32)).strftime("%Y%m%d")
        for day in (old, DAY, "20260909", "20261301", "2026-09-07"):
            with self.assertRaises(lane.Rejected):
                self.plan(days=(day,))

    def test_scope_foreign_and930903_rejected(self):
        for codes in (("930903.CSI",), (CODES[0],), ("999999.SH",)):
            with self.assertRaises(lane.Rejected):
                select_history_day(self.policy, NOW, self.days, frozenset(), {}, codes)

    def test_future_attempt_and_foreign_pair_rejected(self):
        with self.assertRaises(lane.Rejected):
            self.plan(attempts={(self.codes[0], HIST): lane.Attempt(1, NOW + timedelta(seconds=1))})
        with self.assertRaises(lane.Rejected):
            self.plan(occupied=frozenset({(CODES[0], HIST)}))

    def test_no_open_days_not_claimed_complete(self):
        result = select_history_day(self.policy, NOW, (), frozenset(), {}, self.codes)
        self.assertEqual(result["status"], "no_collectable_gaps")
        self.assertFalse(result["history_complete"])

    def test_policy_history_fields_strict_and_disabled_is_no_plan(self):
        for changes in ({"history_mode": "manual-backfill"}, {"history_window_days": 32},
                        {"history_enabled": 1}, {"max_history_attempts_per_run": 61},
                        {"max_history_runtime_seconds": 601}):
            with self.assertRaises(lane.Rejected):
                fixtures(**changes)
        self.policy, _, _ = fixtures(history_enabled=False)
        self.assertEqual(self.plan()["status"], "disabled")


class HistoryPriorityTests(unittest.TestCase):
    def setUp(self):
        self.policy, _, _ = fixtures()
        self.codes = CODES[1:6]
        self.old, self.recent = "20260904", "20260907"

    def plan(self, occupied=frozenset(), attempts=None):
        return select_history_day(self.policy, NOW, (self.old, self.recent),
                                  occupied, attempts or {}, self.codes)

    def singleton_old(self):
        return frozenset((code, self.old) for code in self.codes[1:])

    def test_larger_untried_day_beats_old_singleton(self):
        result = self.plan(self.singleton_old())
        self.assertEqual(result["target_trade_date"], self.recent)
        self.assertEqual(result["requested_codes"], self.codes)
        self.assertEqual(result["selection_policy"], "least_attempted_then_largest_day_then_oldest")
        self.assertFalse(result["history_complete"])

    def test_equal_size_keeps_oldest(self):
        self.assertEqual(self.plan()["target_trade_date"], self.old)

    def test_lower_attempt_count_remains_first_priority(self):
        attempts = {(code, self.recent): lane.Attempt(1, NOW - timedelta(days=2))
                    for code in self.codes}
        self.assertEqual(self.plan(self.singleton_old(), attempts)["target_trade_date"], self.old)

    def test_cooled_items_not_counted_as_size(self):
        attempts = {(code, self.recent): lane.Attempt(0, None, NOW + timedelta(hours=1))
                    for code in self.codes}
        result = self.plan(self.singleton_old(), attempts)
        self.assertEqual(result["target_trade_date"], self.old)
        self.assertEqual(result["cooldown_pairs"], len(self.codes))

    def test_held_and_occupied_never_inflate_size(self):
        self.policy, _, _ = fixtures(quarantined_codes={code: "definition_review"
                                                       for code in self.codes[1:]})
        self.assertEqual(self.plan()["target_trade_date"], self.old)
        self.assertEqual(self.plan()["requested_codes"], self.codes[:1])

    def test_lower_count_selection_not_entire_chosen_day(self):
        attempts = {(self.codes[-1], self.recent): lane.Attempt(1, NOW - timedelta(days=2))}
        self.assertEqual(self.plan(self.singleton_old(), attempts)["requested_codes"], self.codes[:-1])

    def test_after_large_day_filled_singleton_is_selected(self):
        occupied = self.singleton_old() | frozenset((code, self.recent) for code in self.codes)
        result = self.plan(occupied)
        self.assertEqual(result["target_trade_date"], self.old)
        self.assertEqual(result["requested_codes"], self.codes[:1])

    def test_scope_order_is_stable(self):
        codes = tuple(reversed(self.codes))
        result = select_history_day(self.policy, NOW, (self.recent, self.old),
                                    self.singleton_old(), {}, codes)
        self.assertEqual(result["requested_codes"], codes)


class HistoryWorkerTests(unittest.TestCase):
    def setUp(self):
        self.case = entries.EntryTests()
        self.case.setUp()

    def tearDown(self):
        self.case.tearDown()

    def run_history(self, day=HIST):
        case = self.case
        def write(code, target, permit):
            return case.runner.run_once(target, [code], mode=lane.HISTORY_MODE,
                    retry_delay_minutes=None, lease_owner_id=permit.lease_owner_id,
                    collection_permit=permit)
        hooks = lane.Hooks(lambda: case.authority, lambda: NOW, lambda _: True, case.lease,
                           case.existing, case.attempted, write, lambda _: None, case.renew)
        return lane.execute_history(case.policy, day, DAY, "history-offline-run", hooks, (case.code,))

    def history_source(self, code):
        self.case.calls.append(code)
        return entries.worker.SourceReply(({"ts_code": code, "trade_date": HIST, "close": 1100.0,
                    "pre_close": 1000.0, "pct_chg": 10.0, "vol": None, "amount": None},), {})

    def test_real_worker_history_receipt_and_rerun_no_source_keep_current_catalog(self):
        current = self.case.round()
        self.assertEqual(current["counts"], {"newly_accepted": 1})
        db = sqlite3.connect(self.case.database)
        before = db.execute("SELECT status,updated_at FROM index_catalog WHERE code=?", (self.case.code,)).fetchone()
        db.close()
        self.case.calls.clear()
        self.case.runner.price_source = self.history_source
        result = self.run_history()
        self.assertEqual(result["counts"], {"newly_accepted": 1}, result)
        self.assertEqual(result["mode"], lane.HISTORY_MODE)
        self.assertEqual(result["target_trade_date"], HIST)
        self.assertEqual(self.case.existing(self.case.code, HIST).batch_mode, lane.HISTORY_MODE)
        db = sqlite3.connect(self.case.database)
        after = db.execute("SELECT status,updated_at FROM index_catalog WHERE code=?", (self.case.code,)).fetchone()
        db.close()
        self.assertEqual(before, after)
        self.assertEqual(self.run_history()["counts"], {"already_present": 1})
        self.assertEqual(self.case.calls, [self.case.code])

    def test_old_automatic_owned_route_blocked_before_db_or_api(self):
        with patch.object(entries.worker, "runtime_connection", side_effect=AssertionError("no DB")):
            answer = self.case.runner.run_once(HIST, [self.case.code], mode="automatic-backfill")
        self.assertEqual(answer["error_code"], "collection_lane_owns_scope_or_policy_unavailable")
        self.assertEqual(self.case.calls, [])

    def test_history_requires_permit_and_window_before_db(self):
        with patch.object(entries.worker, "runtime_connection", side_effect=AssertionError("no DB")):
            answer = self.case.runner.run_once(HIST, [self.case.code], mode=lane.HISTORY_MODE)
        self.assertEqual(answer["error_code"], "collection_policy_gate_failed")
        for day in (DAY, "20260807", "20260909"):
            with self.assertRaises(lane.Rejected):
                self.run_history(day)
        self.assertEqual(self.case.calls, [])

    def test_historical_response_wrong_date_never_relabels_or_accepts_today(self):
        # Original fixture responds with DAY when asked for HIST.
        result = self.run_history()
        self.assertEqual(result["counts"], {"quarantined": 1}, result)
        self.assertEqual(self.case.existing(self.case.code, HIST).state, "missing")
        self.assertEqual(self.case.existing(self.case.code, DAY).state, "missing")

    def test_history_policy_revoked_after_source_stops_before_financial_write(self):
        def revoked(code):
            reply = self.history_source(code)
            adapters.active_policy.return_value = None
            return reply
        self.case.runner.price_source = revoked
        result = self.run_history()
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(self.case.existing(self.case.code, HIST).state, "missing")

    def test_history_closed_calendar_is_zero_source(self):
        case = self.case
        hooks = lane.Hooks(lambda: case.authority, lambda: NOW, lambda _: False, case.lease,
                           case.existing, case.attempted, lambda *_: self.fail("source"), lambda _: None, case.renew)
        with self.assertRaisesRegex(lane.Rejected, "calendar"):
            lane.execute_history(case.policy, HIST, DAY, "closed-calendar", hooks, (case.code,))

    def test_history_run_white_list_separate_from_current_counts(self):
        module = entries.load_entry("history_receipt_offline", "tools/scheduled_run_receipt.py")
        raw = {"collection_newly_accepted_count": 5, "collection_history_newly_accepted_count": 2,
               "collection_history_trade_date": HIST, "collection_history_status": "scan_complete",
               "collection_history_run_id": "08cf3cbc-c7de-4d98-8a4b-8be03756a2ff", "history_values": [1100]}
        safe = module._sanitize(raw)
        self.assertEqual(safe["collection_newly_accepted_count"], 5)
        self.assertEqual(safe["collection_history_newly_accepted_count"], 2)
        self.assertNotIn("history_values", safe)
        for key, value in (("collection_history_newly_accepted_count", True),
                           ("collection_history_status", "success"), ("collection_history_trade_date", "today")):
            self.assertNotIn(key, module._sanitize({key: value}))

    def test_production_adapter_runs_current_then_one_history_with_separate_receipts(self):
        case = self.case
        def ro():
            db = sqlite3.connect(case.database.as_uri() + "?mode=ro", uri=True)
            db.execute("PRAGMA query_only=ON")
            return db
        def precise_source(code, target, _permit):
            case.calls.append((code, target))
            return entries.worker.SourceReply(({"ts_code": code, "trade_date": target, "close": 1100.0,
                       "pre_close": 1000.0, "pct_chg": 10.0, "vol": None, "amount": None},), {})
        plan = {"status": "ready", "target_trade_date": HIST, "requested_codes": (case.code,)}
        import tools.run_authorized_after_close_monitoring as projections
        import daily_valuation.price_history_snapshot as calendar_reader
        original_connection = entries.worker.runtime_connection
        with ExitStack() as stack:
            stack.enter_context(patch.object(adapters, "__file__", str(adapters.ROOT / "production_adapters.py")))
            stack.enter_context(patch.object(adapters, "_read_connection", side_effect=ro))
            stack.enter_context(patch.object(adapters, "current_authority", return_value=case.authority))
            stack.enter_context(patch.object(adapters, "_history_plan", return_value=plan))
            stack.enter_context(patch.object(adapters, "CheckpointStore", return_value=CheckpointStore(
                Path(case.temp.name) / "progress", case.policy.sha256, case.policy.owned_codes)))
            stack.enter_context(patch.dict("sys.modules", {"guanlan_update_worker": entries.worker}))
            stack.enter_context(patch.object(entries.worker, "DailyUpdateWorker", return_value=case.runner))
            stack.enter_context(patch.object(entries.worker, "runtime_connection",
                                            side_effect=lambda _path=None: original_connection(case.database)))
            stack.enter_context(patch.object(entries.worker, "_utc_now", return_value=NOW))
            stack.enter_context(patch.object(case.runner, "_call_price_source", side_effect=precise_source))
            stack.enter_context(patch.object(calendar_reader, "calendar_days", return_value={DAY, HIST}))
            for method in ("publish_desktop_monitoring_market", "publish_desktop_monitoring_status", "publish_desktop_retained_history"):
                stack.enter_context(patch.object(projections, method, side_effect=lambda value: value))
            result = adapters.execute_production(NOW, requested_codes=(case.code,))
            self.assertEqual(result["status"], "scan_complete", result)
            self.assertEqual(result["collection_newly_accepted_count"], 1)
            self.assertEqual(result["collection_history_newly_accepted_count"], 1)
            self.assertEqual(result["collection_history_trade_date"], HIST)
            self.assertNotEqual(result["collection_run_id"], result["collection_history_run_id"])
            self.assertFalse(result["collection_data_complete"])  # Not all owned codes.
            repeated = adapters.execute_production(NOW, requested_codes=(case.code,))
            self.assertEqual(repeated["collection_already_present_count"], 1)
            self.assertEqual(repeated["collection_history_already_present_count"], 1)
            self.assertEqual(len(case.calls), 2)
            self.assertNotEqual(case.existing(case.code, DAY).batch_id, case.existing(case.code, HIST).batch_id)


class LiveBoundaryTests(unittest.TestCase):
    def full_existing(self):
        policy, authority, _ = fixtures()
        fake = MemoryAdapters(policy)
        for code in policy.owned_codes:
            fake.rows[code] = lane.Existing("accepted", DAY, "prior-valid-batch", "a" * 64, "scheduled")
        return policy, authority, fake

    def test_revoke_or_midnight_during_all_existing_scan_must_block(self):
        for change in ("license", "midnight"):
            policy, authority, fake = self.full_existing()
            def existing(code, target):
                if change == "license":
                    fake.authority_value = replace(authority, entitled=False)
                else:
                    fake.now = NOW + timedelta(hours=4)
                return fake.rows[code]
            result = lane.execute(policy, DAY, "live-check", fake.hooks(existing=existing))
            self.assertEqual(result["status"], "blocked")
            self.assertFalse(result["data_complete"])

    def test_all_existing_lease_loss_detected_before_complete(self):
        policy, _, fake = self.full_existing()
        def existing(code, target):
            fake.locked = False
            return fake.rows[code]
        result = lane.execute(policy, DAY, "lease-lost", fake.hooks(existing=existing))
        self.assertEqual(result["error_code"], "collection_lease_lost")
        self.assertFalse(result["data_complete"])
        self.assertEqual(fake.calls, [])

    def test_success_nonempty_error_is_not_accepted(self):
        policy, _, _ = fixtures()
        fake = MemoryAdapters(policy)
        original = fake.worker
        def bad(*args):
            return {**original(*args), "error_code": "license_unverified"}
        result = lane.execute(policy, DAY, "bad-success", fake.hooks(worker=bad), policy.owned_codes[:1])
        self.assertEqual(result["status"], "blocked")
        self.assertNotIn("newly_accepted", result["counts"])

    def test_history_cross_midnight_during_existing_scan_is_blocked(self):
        policy, _, fake = self.full_existing()
        def existing(code, target):
            fake.now = NOW + timedelta(hours=4)
            return lane.Existing("accepted", HIST, "prior-valid-batch", "a" * 64, "manual-backfill")
        result = lane.execute_history(policy, HIST, DAY, "history-midnight", fake.hooks(existing=existing), policy.owned_codes[:1])
        self.assertEqual(result["status"], "blocked")
        self.assertFalse(result["data_complete"])

    def test_same_batch_metric_or_valuation_is_rejected_only_for_new_modes(self):
        import test_collection_readback as fixture
        for table in ("index_metrics_daily", "valuation_daily"):
            case = fixture.ReadbackTests()
            case.setUp()
            try:
                case.seed()
                case.db.execute(f"CREATE TABLE {table}(batch_id TEXT, code TEXT)")
                case.db.execute(f"INSERT INTO {table} VALUES(?,?)", ("another-batch", fixture.CODE))
                self.assertEqual(case.audit().state, "accepted")
                case.db.execute(f"INSERT INTO {table} VALUES(?,?)", ("offline-batch", fixture.CODE))
                self.assertEqual(case.audit().state, "invalid")
            finally:
                case.tearDown()

    def test_real_legacy_formal_schema_needs_empty_disabled_layer(self):
        import test_collection_readback as fixture
        case = fixture.ReadbackTests()
        case.setUp()
        try:
            case.seed()
            case.db.execute("CREATE TABLE valuation_daily(code TEXT, trade_date TEXT, score REAL)")
            self.assertEqual(case.audit().state, "accepted")
            case.db.execute("INSERT INTO valuation_daily VALUES(?,?,?)", ("other.SH", DAY, 123))
            self.assertEqual(case.audit().state, "invalid")
            case.db.execute("INSERT INTO valuation_daily VALUES(?,?,?)", (fixture.CODE, DAY, 123))
            self.assertEqual(case.audit().state, "invalid")
        finally:
            case.tearDown()

    def test_unknown_unlinked_metric_or_formal_schema_fails_closed(self):
        import test_collection_readback as fixture
        for table in ("index_metrics_daily", "valuation_daily"):
            case = fixture.ReadbackTests()
            case.setUp()
            try:
                case.seed()
                case.db.execute(f"CREATE TABLE {table}(code TEXT)")
                self.assertEqual(case.audit().state, "invalid")
            finally:
                case.tearDown()


if __name__ == "__main__":
    unittest.main()
