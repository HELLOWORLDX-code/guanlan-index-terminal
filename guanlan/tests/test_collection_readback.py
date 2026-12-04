"""Real production worker receipt routines against SQLite :memory: only."""
from datetime import datetime, timedelta, timezone
import importlib.util
import json
from pathlib import Path
import sqlite3
import sys
import unittest

from collection_lane import MODE
from collection_readback import read_existing, read_attempt

ROOT = Path("E:/观澜指数估值软件/guanlan")
sys.dont_write_bytecode = True
sys.path.append(str(ROOT))
spec = importlib.util.spec_from_file_location("receipt_worker_offline", ROOT / "guanlan_update_worker.py")
worker = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = worker
spec.loader.exec_module(worker)
NOW = datetime(2026, 9, 8, 12, 0, tzinfo=timezone.utc)
CODE, DAY = "399001.SZ", "20260908"


class ReadbackTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        worker.ensure_monitor_schema(self.db)
        self.db.execute("INSERT INTO index_catalog(code,name) VALUES(?,?)", (CODE, "offline-test"))
        self.db.commit()
        self.runner = worker.DailyUpdateWorker(clock=lambda: NOW)
        self.raw = {"ts_code": CODE, "trade_date": DAY, "close": 1100.0, "pre_close": 1000.0,
                    "pct_chg": 10.0, "vol": 123.0, "amount": 456.0}

    def tearDown(self):
        self.db.close()

    def seed(self, mode=MODE, target=DAY):
        raw = dict(self.raw, trade_date=target)
        receipt, error = worker._controlled_receipt(CODE, target, worker.SourceReply((raw,), {}), mode, "tushare_entitled")
        self.assertEqual(error, "")
        row = worker._valid_row(raw, CODE, target)
        self.runner._start_batch(self.db, "offline-batch", target, NOW, mode, 0)
        self.runner._record_accepted_item(self.db, "offline-batch", CODE, target, row, receipt, NOW)
        self.runner._finish_batch(self.db, "offline-batch", "success", 1, 0)

    def audit(self):
        return read_existing(self.db, CODE, DAY, worker)

    def test_missing_has_no_price(self):
        self.assertEqual(self.audit().state, "missing")

    def test_real_worker_digest_and_full_chain_are_accepted(self):
        self.seed()
        before = self.db.total_changes
        accepted = self.audit()
        self.assertEqual(accepted.state, "accepted")
        self.assertEqual(accepted.batch_mode, MODE)
        self.assertEqual(accepted.data_date, DAY)
        self.assertEqual(self.db.total_changes, before)

    def test_prior_scheduled_and_manual_rows_are_not_relabelled(self):
        for mode in ("scheduled", "manual", "manual-backfill", "automatic-backfill", "monitoring-cohort-02-next60"):
            with self.subTest(mode=mode):
                self.tearDown()
                self.setUp()
                self.seed(mode)
                self.assertEqual(self.audit().batch_mode, mode)

    def test_all_financial_values_are_digest_bound(self):
        for field in ("close", "prev_close", "pct_chg", "volume", "amount"):
            with self.subTest(field=field):
                self.tearDown()
                self.setUp()
                self.seed()
                self.db.execute(f"UPDATE index_daily SET {field}={field}+1")
                self.assertEqual(self.audit().state, "invalid")

    def test_optional_null_liquidity_is_preserved(self):
        self.raw.update(vol=None, amount=None)
        self.seed()
        self.assertEqual(self.audit().state, "accepted")

    def test_receipt_identity_date_license_source_and_units_mutations(self):
        for field, wrong in (("provider_code", "000001.SH"), ("canonical_code", "000001.SH"),
                ("variant", "TR"), ("license_status", "unverified"), ("actual_data_date", "20260907"),
                ("target_trade_date", "20260907"), ("source", "unknown"), ("source_tier", "unknown"),
                ("api_or_file", "index_dailybasic"), ("units", "{}"), ("returned_fields", "[]"),
                ("requested_fields", "[]"), ("parser_version", "unknown"), ("response_digest", "0" * 64),
                ("unit", "{}"), ("fields", "index_dailybasic"), ("fetched_at", "2026-09-07T12:00:00")):
            with self.subTest(field=field):
                self.tearDown()
                self.setUp()
                self.seed()
                self.db.execute(f"UPDATE source_receipt SET {field}=?", (wrong,))
                self.assertEqual(self.audit().state, "invalid")

    def test_price_identity_and_mode_mutations(self):
        for table, field, wrong in (("index_daily", "quality_status", "pending"),
                ("index_daily", "provider_code", "000001.SH"), ("index_daily", "canonical_code", "000001.SH"),
                ("index_daily", "variant", "TR"), ("index_daily", "batch_id", "different"),
                ("daily_update_batches", "mode", "arbitrary-bypass"),
                ("daily_update_batches", "status", "running"), ("daily_update_items", "status", "delayed"),
                ("update_runs", "success_count", 2)):
            with self.subTest(table=table, field=field):
                self.tearDown()
                self.setUp()
                self.seed()
                self.db.execute(f"UPDATE {table} SET {field}=?", (wrong,))
                self.assertEqual(self.audit().state, "invalid")

    def test_duplicate_receipt_cannot_join_one_arbitrarily(self):
        self.seed()
        columns = [row[1] for row in self.db.execute("PRAGMA table_info(source_receipt)") if row[1] != "id"]
        names = ",".join(columns)
        self.db.execute(f"INSERT INTO source_receipt({names}) SELECT {names} FROM source_receipt")
        self.assertEqual(self.audit().state, "invalid")

    def test_current_mode_requires_single_item_batch(self):
        self.seed()
        self.db.execute("INSERT INTO daily_update_items(batch_id,code,target_trade_date,status,updated_at) VALUES(?,?,?,?,?)",
                        ("offline-batch", "000001.SH", DAY, "updated", NOW.isoformat()))
        self.assertEqual(self.audit().state, "invalid")

    def test_legacy_batch_counter_timestamp_and_error_self_consistency(self):
        for field, wrong in (("success_count", 0), ("fail_count", -1), ("started_at", "invalid"),
                             ("ended_at", "2026-09-07T12:00:00"), ("message", "unbound-error")):
            with self.subTest(field=field):
                self.tearDown()
                self.setUp()
                self.seed("scheduled")
                self.db.execute(f"UPDATE daily_update_batches SET {field}=?", (wrong,))
                # Make matching run metadata insufficient to hide bad counters/times.
                self.db.execute(f"UPDATE update_runs SET {field}=?", (wrong,))
                self.assertEqual(self.audit().state, "invalid")

    def test_historical_row_never_satisfies_today(self):
        self.seed("automatic-backfill", "20260907")
        self.assertEqual(self.audit().state, "missing")
        self.assertEqual(read_existing(self.db, CODE, "20260907", worker).data_date, "20260907")

    def test_fairness_and_empty_cooldown_come_from_durable_items(self):
        self.runner._start_batch(self.db, "offline-batch", DAY, NOW, MODE, 0)
        self.runner._record_blocked_item(self.db, "offline-batch", CODE, DAY, "provider_empty_response", NOW, MODE, None)
        self.runner._finish_batch(self.db, "offline-batch", "delayed", 0, 1)
        attempt = read_attempt(self.db, CODE, DAY)
        self.assertEqual(attempt.count, 1)
        self.assertEqual(attempt.next_attempt_at, NOW + timedelta(hours=24))
        # A new reader instance obtains exactly the same progress.
        self.assertEqual(read_attempt(self.db, CODE, DAY), attempt)
        self.assertEqual(read_attempt(self.db, CODE, "20260907").count, 0)

    def test_hard_rejection_happens_before_select(self):
        class NoSelect:
            def execute(self, *args):
                raise AssertionError("must not open/read database")
        with self.assertRaises(ValueError):
            read_existing(NoSelect(), "930903.CSI", DAY, worker)

    def test_explicit_current_day_empty_retry_uses_one_hour(self):
        self.runner._start_batch(self.db, "offline-batch", DAY, NOW, MODE, 0)
        self.runner._record_blocked_item(self.db, "offline-batch", CODE, DAY, "provider_empty_response", NOW, MODE, None)
        self.runner._finish_batch(self.db, "offline-batch", "delayed", 0, 1)
        before = self.db.total_changes
        current = read_attempt(self.db, CODE, DAY, as_of_date=DAY)
        self.assertEqual(current.next_attempt_at, NOW + timedelta(hours=1))
        self.assertEqual(current.count, 1)
        self.assertEqual(read_attempt(self.db, CODE, DAY, as_of_date=DAY), current)
        self.assertEqual(read_attempt(self.db, CODE, DAY, as_of_date="20260909").next_attempt_at,
                         NOW + timedelta(hours=24))
        self.assertEqual(read_attempt(self.db, CODE, DAY).next_attempt_at, NOW + timedelta(hours=24))
        self.assertEqual(self.db.total_changes, before)

    def test_invalid_retry_context_rejected_before_database_read(self):
        class NoSelect:
            def execute(self, *args):
                raise AssertionError("must reject before SELECT")
        for target, as_of in (("20260910", "20260909"), (DAY, "20260230"),
                              (DAY, "2026-09-09"), (DAY, 20260909), ("x", DAY)):
            with self.subTest(target=target, as_of=as_of), self.assertRaises(ValueError):
                read_attempt(NoSelect(), CODE, target, as_of_date=as_of)


if __name__ == "__main__":
    unittest.main()
