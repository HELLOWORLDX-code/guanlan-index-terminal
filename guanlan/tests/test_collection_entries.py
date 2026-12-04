from contextlib import contextmanager
from datetime import datetime, timezone
import importlib.util
import importlib
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch

import collection_lane as lane
import production_adapters as adapters
from collection_readback import read_existing, read_attempt
from test_collection_lane import fixtures, NOW, DAY

ROOT = Path("E:/观澜指数估值软件/guanlan")
sys.dont_write_bytecode = True
sys.path.append(str(ROOT))
HERE = Path(__file__).resolve().parent
# Candidate keeps its frozen entry tree; installed tests exercise real ROOT.
ENTRY = HERE / "entry-candidates" if (HERE / "entry-candidates").is_dir() else ROOT
if ENTRY == ROOT:
    # Exercise the installed canonical module; never duplicate the worker under tests.
    import guanlan_update_worker as worker
else:
    spec = importlib.util.spec_from_file_location("collection_guarded_worker", ENTRY / "guanlan_update_worker.py")
    worker = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = worker
    spec.loader.exec_module(worker)


def load_entry(name, relative):
    if ENTRY == ROOT:
        return importlib.import_module("tools." + Path(relative).stem)
    entry_spec = importlib.util.spec_from_file_location(name, ENTRY / relative)
    module = importlib.util.module_from_spec(entry_spec)
    sys.modules[name] = module
    entry_spec.loader.exec_module(module)
    return module


class FrozenDateTime(datetime):
    @classmethod
    def now(cls, tz=None):
        return NOW.astimezone(tz) if tz else NOW.replace(tzinfo=None)


class EntryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.database = Path(self.temp.name) / "synthetic.db"
        self.policy, self.authority, _ = fixtures()
        self.code = "000003.SH"
        self.patches = [patch.object(worker, "RUNTIME_DB", self.database),
                        patch.object(adapters, "active_policy", return_value=self.policy),
                        patch.object(adapters, "datetime", FrozenDateTime),
                        patch.object(worker, "_issue_tushare_preflight_permit", return_value=object())]
        for p in self.patches:
            p.start()
        db = worker.runtime_connection(self.database)
        worker.ensure_monitor_schema(db)
        # Explicitly simulate root's separately reviewed index migration.
        # Worker candidate itself performs no new schema/index migration.
        db.execute("CREATE INDEX idx_index_daily_batch_trace ON index_daily(batch_id)")
        db.execute("INSERT INTO index_catalog(code,name) VALUES(?,?)", (self.code, "offline-fixture"))
        db.close()
        self.calls = []
        self.revoke = False
        def source(code):
            self.calls.append(code)
            if self.revoke:
                adapters.active_policy.return_value = None
            return worker.SourceReply(({"ts_code": code, "trade_date": DAY, "close": 1100.0,
                                        "pre_close": 1000.0, "pct_chg": 10.0, "vol": None, "amount": None},), {})
        self.runner = worker.DailyUpdateWorker(db_path=self.database, price_source=source,
                                              market_open=lambda _: (True, {}, ""), clock=lambda: NOW)

    def tearDown(self):
        for p in reversed(self.patches):
            p.stop()
        self.temp.cleanup()

    @contextmanager
    def lease(self):
        db = worker.runtime_connection(self.database)
        owner = "offline-original-worker-lease"
        self.assertTrue(worker._acquire_lock(db, owner, NOW))
        db.close()
        try:
            yield owner
        finally:
            db = worker.runtime_connection(self.database)
            worker._release_lock(db, owner)
            db.close()

    def existing(self, code, day):
        db = sqlite3.connect(self.database.as_uri() + "?mode=ro", uri=True)
        try:
            return read_existing(db, code, day, worker)
        finally:
            db.close()

    def attempted(self, code, day):
        db = sqlite3.connect(self.database.as_uri() + "?mode=ro", uri=True)
        try:
            return read_attempt(db, code, day)
        finally:
            db.close()

    def round(self):
        def write(code, target, permit):
            return self.runner.run_once(target, [code], mode=lane.MODE, retry_delay_minutes=None,
                lease_owner_id=permit.lease_owner_id, collection_permit=permit)
        hooks = lane.Hooks(lambda: self.authority, lambda: NOW, lambda _: True, self.lease,
                           self.existing, self.attempted, write, lambda _: None, self.renew)
        return lane.execute(self.policy, DAY, "entry-offline-run", hooks, (self.code,))

    def renew(self, owner):
        db = worker.runtime_connection(self.database)
        try:
            if not worker._renew_lock(db, owner, NOW):
                raise lane.Rejected("collection_lease_lost")
        finally:
            db.close()

    def test_guarded_real_worker_pipeline_and_idempotent_second_round(self):
        result = self.round()
        self.assertEqual(result["status"], "scan_complete", result)
        self.assertEqual(result["counts"], {"newly_accepted": 1})
        first = self.existing(self.code, DAY)
        repeated = self.round()
        self.assertEqual(repeated["counts"], {"already_present": 1})
        self.assertEqual(self.calls, [self.code])
        self.assertEqual(self.existing(self.code, DAY), first)

    def test_missing_permit_and_unknown_new_mode_never_reach_db_or_source(self):
        with patch.object(worker, "runtime_connection", side_effect=AssertionError("no DB")):
            for mode in (lane.MODE, "per-index-current-v2"):
                value = self.runner.run_once(DAY, [self.code], mode=mode)
                self.assertEqual(value["error_code"], "collection_policy_gate_failed")
        self.assertEqual(self.calls, [])

    def test_old_cohort_direct_worker_cannot_write_collection_owned_code(self):
        with patch.object(worker, "runtime_connection", side_effect=AssertionError("no DB")):
            value = self.runner.run_once(DAY, [self.code], mode="monitoring-cohort-02-next60")
        self.assertEqual(value["error_code"], "collection_lane_owns_scope_or_policy_unavailable")
        self.assertEqual(self.calls, [])

    def test_new_policy_revoked_after_source_cannot_accept_financial_row(self):
        self.revoke = True
        result = self.round()
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(result["error_code"], "collection_policy_gate_failed")
        self.assertEqual(self.existing(self.code, DAY).state, "missing")

    def test_candidate_location_guard_prevents_actual_production_execution(self):
        with patch.object(adapters, "__file__", str(Path(self.temp.name) / "production_adapters.py")), \
             patch.object(adapters, "active_policy", side_effect=AssertionError("no policy/DB/API")):
            with self.assertRaisesRegex(lane.Rejected, "candidate_not_installed"):
                adapters.execute_production()

    def test_required_indexes_preinstalled_by_separate_schema_migration(self):
        db = sqlite3.connect(self.database)
        try:
            adapters._assert_readback_indexes(db)
            db.execute("DROP INDEX idx_index_daily_batch_trace")
            with self.assertRaisesRegex(lane.Rejected, "readback_index_missing"):
                adapters._assert_readback_indexes(db)
        finally:
            db.close()

    def test_disabled_policy_does_not_claim_new_lane(self):
        with patch.object(adapters, "active_policy", return_value=None):
            adapters.legacy_collection_guard((self.code,))

    def test_active_policy_empty_legacy_scope_rejected_before_db_expansion(self):
        with patch.object(worker, "runtime_connection", side_effect=AssertionError("no DB expansion")):
            for mode, target in (("automatic-backfill", "20260907"), ("monitoring-cohort-02-next60", DAY)):
                for codes in (None, []):
                    with self.subTest(mode=mode, codes=codes):
                        value = self.runner.run_once(target, codes, mode=mode)
                        self.assertEqual(value["error_code"], "collection_lane_owns_scope_or_policy_unavailable")
        self.assertEqual(self.calls, [])

    def test_absent_policy_keeps_old_empty_scope_guard_behavior(self):
        with patch.object(adapters, "active_policy", return_value=None):
            adapters.legacy_collection_guard(())

    def test_staged_v2_dispatch_does_not_run_legacy_cohort(self):
        module = load_entry("staged_offline_v2", "tools/run_authorized_staged_rollout.py")
        with patch.object(module, "select_next_pending_cohort", side_effect=AssertionError("no old writer")), \
             patch.object(adapters, "execute_production", return_value={"status": "scan_complete", "scheduled_per_index_collection": True}) as run:
            value = module.execute(NOW)
            self.assertEqual(value["status"], "scan_complete")
            run.assert_called_once_with(NOW)

    def test_staged_broken_policy_cannot_fall_back_to_old_writer(self):
        module = load_entry("staged_offline_bad_policy", "tools/run_authorized_staged_rollout.py")
        with patch.object(module, "select_next_pending_cohort", side_effect=AssertionError("no old writer")), \
             patch.object(adapters, "active_policy", side_effect=lane.Rejected("tampered")):
            self.assertEqual(module.execute(NOW)["error_code"], "collection_policy_unavailable")

    def test_staged_absent_policy_keeps_legacy_selection(self):
        module = load_entry("staged_offline_v1", "tools/run_authorized_staged_rollout.py")
        with patch.object(adapters, "active_policy", return_value=None), \
             patch.object(module, "select_next_pending_cohort", return_value={"status": "complete"}) as select:
            self.assertEqual(module.execute(NOW)["status"], "complete")
            select.assert_called_once()

    def test_scheduled_receipt_keeps_new_lane_link_but_not_values(self):
        module = load_entry("receipt_offline_v2", "tools/scheduled_run_receipt.py")
        raw = {"status": "scan_complete", "scheduled_per_index_collection": True,
               "collection_run_id": "08cf3cbc-c7de-4d98-8a4b-8be03756a2ff",
               "collection_policy_sha256": "a" * 64, "collection_data_complete": False,
               "collection_scan_status": "scan_complete", "collection_attempt_count": 12,
               "collection_empty_count": 3, "records": [{"close": 1200}], "Token": "forbidden"}
        safe = module._sanitize(raw)
        self.assertEqual(safe["collection_run_id"], raw["collection_run_id"])
        self.assertEqual(safe["collection_attempt_count"], 12)
        self.assertNotIn("records", safe)
        self.assertNotIn("Token", safe)
        for key, value in (("collection_attempt_count", True), ("collection_empty_count", 300),
                           ("collection_data_complete", 1), ("collection_scan_status", {}),
                           ("collection_policy_sha256", "bad"), ("collection_run_id", "../../bad")):
            self.assertNotIn(key, module._sanitize({key: value}))


if __name__ == "__main__":
    unittest.main()
