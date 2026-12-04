"""Offline tests for the post-close worker; no browser or network is used."""
from __future__ import annotations

import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import guanlan_update_worker as worker_module
from guanlan_update_worker import DailyUpdateWorker, SourceReply, ensure_monitor_schema, runtime_connection


NOW = datetime(2026, 8, 14, 16, 0, 0)


def open_market(target: str):
    return True, {"source": "offline", "api_name": "trade_cal", "target": target, "is_open": 1}, ""


def closed_market(target: str):
    return False, {"source": "offline", "api_name": "trade_cal", "target": target, "is_open": 0}, "market_closed_or_unverified"


def reply(code: str, close: object = 100.0, target: str = "20260814", **extra: object) -> SourceReply:
    provider_code = {"000300.CSI": "000300.SH", "000905.CSI": "000905.SH"}.get(code, code)
    row = {
        "ts_code": provider_code,
        "trade_date": target,
        "close": close,
        "pre_close": 99.70,
        "pct_chg": 0.30,
        "vol": 1.0,
        "amount": 1.0,
        **extra,
    }
    return SourceReply(
        (row,),
        {
            "source": "Tushare",
            "source_tier": "tushare",
            "license_status": "offline_test",
            "api_or_file": "index_daily",
            "canonical_code": code,
            "provider_code": provider_code,
            "requested_fields": ("ts_code", "trade_date", "close", "pre_close", "pct_chg", "vol", "amount"),
            "returned_fields": ("ts_code", "trade_date", "close", "pre_close", "pct_chg", "vol", "amount"),
            "target_trade_date": target,
            "actual_data_date": target,
            "units": {
                "ts_code": "provider_identifier",
                "trade_date": "yyyymmdd",
                "close": "index_points",
                "pre_close": "index_points",
                "pct_chg": "percent",
                "vol": "provider_declared",
                "amount": "provider_declared",
            },
            "variant": "PR",
            "parser_version": "tushare-index-daily-v1",
        },
    )


class OfflineDailyUpdateWorker(DailyUpdateWorker):
    """Use the worker's sealed offline test mode for injected sources only."""

    def run_once(self, *args, mode: str = "manual", **kwargs):
        return super().run_once(*args, mode="test" if mode == "manual" else mode, **kwargs)

    def run_retry_cycle(self, *args, mode: str = "scheduled", **kwargs):
        return super().run_retry_cycle(*args, mode="test" if mode == "scheduled" else mode, **kwargs)


class DailyWorkerTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db = Path(self.temp.name) / "guanlan_mvp.db"
        self.original_runtime = worker_module.RUNTIME_DB
        worker_module.RUNTIME_DB = self.db
        conn = runtime_connection(self.db)
        try:
            ensure_monitor_schema(conn)
            conn.execute("INSERT INTO index_catalog(code,name,category,subcategory,model) VALUES(?,?,?,?,?)", ("000300.CSI", "沪深300", "宽基", "宽基", "监测"))
            conn.execute("INSERT INTO index_catalog(code,name,category,subcategory,model) VALUES(?,?,?,?,?)", ("000922.CSI", "中证红利", "红利", "红利", "监测"))
        finally:
            conn.close()

    def tearDown(self):
        worker_module.RUNTIME_DB = self.original_runtime
        self.temp.cleanup()

    def make_worker(self, source, calendar=open_market):
        return OfflineDailyUpdateWorker(self.db, price_source=source, market_open=calendar, clock=lambda: NOW)

    def count(self, sql, args=()):
        conn = runtime_connection(self.db)
        try:
            return conn.execute(sql, args).fetchone()[0]
        finally:
            conn.close()

    def test_production_preflight_fails_closed_before_source_or_calendar(self):
        source_calls, calendar_calls = [], []
        worker = DailyUpdateWorker(
            self.db,
            price_source=lambda code: source_calls.append(code) or reply(code),
            market_open=lambda target: calendar_calls.append(target) or open_market(target),
            clock=lambda: NOW,
        )
        result = worker.run_once("20260814", ["000300.CSI"])
        self.assertEqual("restricted", result["status"])
        self.assertEqual("license_unverified", result["error_code"])
        self.assertEqual([], source_calls)
        self.assertEqual([], calendar_calls)
        self.assertEqual(0, self.count("SELECT count(*) FROM index_daily"))

    def test_market_closed_identity_future_and_bad_points_fail_closed(self):
        self.assertEqual("restricted", self.make_worker(lambda c: reply(c), closed_market).run_once("20260814", ["000300.CSI"])["status"])
        self.assertEqual("blocked", self.make_worker(lambda c: reply(c)).run_once("20260815", ["000300.CSI"])["status"])
        for bad in (0, -1, float("nan"), float("inf")):
            self.assertEqual("exception", self.make_worker(lambda c, value=bad: reply(c, value)).run_once("20260814", ["000300.CSI"])["status"])
        bad_identity = SourceReply(({"ts_code": "000922.SH", "trade_date": "20260814", "close": 100},), {"source": "offline", "api_name": "index_daily"})
        self.assertEqual("restricted", self.make_worker(lambda c: bad_identity).run_once("20260814", ["000300.CSI"])["status"])
        self.assertEqual(0, self.count("SELECT count(*) FROM index_daily"))

    def test_duplicate_date_single_failure_partial_and_idempotency(self):
        duplicate = SourceReply((reply("000300.CSI").rows[0], reply("000300.CSI").rows[0]), {"source": "offline", "api_name": "index_daily"})
        self.assertEqual("exception", self.make_worker(lambda c: duplicate).run_once("20260814", ["000300.CSI"])["status"])
        def mixed(code):
            return reply(code) if code == "000300.CSI" else SourceReply((), {"source": "offline"}, "single_item_failure")
        result = self.make_worker(mixed).run_once("20260814")
        self.assertEqual("delayed", result["status"])
        self.assertEqual(1, self.count("SELECT count(*) FROM index_daily WHERE code='000300.CSI'"))
        self.make_worker(lambda c: reply(c)).run_once("20260814", ["000300.CSI"])
        self.assertEqual(1, self.count("SELECT count(*) FROM index_daily WHERE code='000300.CSI'"))

    def test_retry_lock_cleanup_and_no_valuation_write(self):
        attempts = {"n": 0}
        def flaky(code):
            attempts["n"] += 1
            return SourceReply((), {"source": "offline"}, "temporary") if attempts["n"] == 1 else reply(code)
        sleeps = []
        result = self.make_worker(flaky).run_retry_cycle("20260814", sleep=lambda seconds: sleeps.append(seconds))
        self.assertEqual("success", result["status"])
        self.assertEqual([300], sleeps)
        self.assertEqual(0, self.count("SELECT count(*) FROM daily_update_locks"))
        self.assertEqual(0, self.count("SELECT count(*) FROM valuation_daily") if self.count("SELECT count(*) FROM sqlite_master WHERE type='table' AND name='valuation_daily'") else 0)
        conn = runtime_connection(self.db)
        try:
            conn.execute("INSERT INTO daily_update_locks(lock_name,owner_id,acquired_at,expires_at) VALUES(?,?,?,?)", (worker_module.LOCK_NAME, "other", "2026-08-14T16:00:00", "2026-08-14T17:00:00"))
        finally:
            conn.close()
        self.assertEqual("locked", self.make_worker(lambda c: reply(c)).run_once("20260814", ["000300.CSI"])["status"])


class DailyWorker002BoundaryTest(unittest.TestCase):
    """P0-002: all data paths use a temporary SQLite database and fake sources."""

    five_codes = ("000300.CSI", "000905.CSI", "000922.CSI", "H30269.CSI", "399971.SZ")

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db = Path(self.temp.name) / "guanlan_mvp.db"
        self.original_runtime = worker_module.RUNTIME_DB
        worker_module.RUNTIME_DB = self.db
        connection = runtime_connection(self.db)
        try:
            ensure_monitor_schema(connection)
            for code in self.five_codes:
                connection.execute("INSERT INTO index_catalog(code,name,category,subcategory,model,status) VALUES(?,?,?,?,?,?)", (code, code, "test", "test", "monitor", "formal" if code == "000300.CSI" else "monitoring"))
            connection.execute("CREATE TABLE valuation_daily(code TEXT,trade_date TEXT,score REAL,primary_metric TEXT,percentile REAL,model_version TEXT,status TEXT,reason TEXT)")
            connection.executemany("INSERT INTO valuation_daily VALUES(?,?,?,?,?,?,?,?)", [("sentinel-a", "20200101", 1.0, "PE", .1, "v1", "seed", "do-not-change"), ("sentinel-b", "20200102", 2.0, "PB", .2, "v1", "seed", "do-not-change")])
            connection.execute("CREATE TABLE index_metrics_daily(code TEXT,trade_date TEXT,metric TEXT,value REAL,unit TEXT,basis TEXT,variant TEXT,source TEXT,fetched_at TEXT,quality_status TEXT,PRIMARY KEY(code,trade_date,metric,source))")
            connection.executemany("INSERT INTO index_metrics_daily VALUES(?,?,?,?,?,?,?,?,?,?)", [("000300.CSI", "20260813", "PE", 10.0, "x", "legacy", "PR", "legacy", "t", "accepted"), ("000905.CSI", "20260813", "PB", 1.0, "x", "legacy", "PR", "legacy", "t", "accepted"), ("000922.CSI", "20260813", "DY", 3.0, "x", "seed", "NOT_APPLICABLE", "seed", "t", "restricted_legacy"), ("H30269.CSI", "20260813", "PE", 8.0, "x", "seed", "NOT_APPLICABLE", "seed", "t", "restricted_legacy"), ("399971.SZ", "20260813", "PS", 2.0, "x", "seed", "NOT_APPLICABLE", "seed", "t", "restricted_legacy")])
            connection.executemany("INSERT INTO index_daily(code,trade_date,close,source,fetched_at,quality_status) VALUES(?,?,?,?,?,?)", [("000300.CSI", "20260813", 99.0, "offline", "t", "accepted"), ("000300.CSI", "20260815", 101.0, "offline", "t", "accepted")])
        finally:
            connection.close()

    def tearDown(self):
        worker_module.RUNTIME_DB = self.original_runtime
        self.temp.cleanup()

    def worker(self, source, calendar=open_market):
        return OfflineDailyUpdateWorker(self.db, price_source=source, market_open=calendar, clock=lambda: NOW)

    def rows(self, sql, args=()):
        connection = runtime_connection(self.db)
        try:
            return [tuple(row) for row in connection.execute(sql, args).fetchall()]
        finally:
            connection.close()

    def valuation_sentinel(self):
        return self.rows("SELECT code,trade_date,score,primary_metric,percentile,model_version,status,reason FROM valuation_daily ORDER BY code")

    def test_002_worker_has_no_legacy_gui_dependency_and_keeps_formal_gate_closed(self):
        source = Path(worker_module.__file__).read_text(encoding="utf-8")
        self.assertIn("no UI/browser dependency", source)
        self.assertNotIn("guanlan_app", source)
        self.assertEqual(
            [("000300.CSI", 0)],
            self.rows(
                "SELECT code,formal_valuation_enabled FROM index_catalog WHERE code='000300.CSI'"
            ),
        )
        self.assertEqual(2, len(self.valuation_sentinel()))

    def test_002_date_lease_and_second_process_boundaries(self):
        before = self.valuation_sentinel()
        self.assertEqual("exception", self.worker(lambda c: reply(c, target="20260813")).run_once("20260813", ["000300.CSI"])["status"])
        self.assertEqual("dry_run", self.worker(lambda c: reply(c, target="20260813")).run_once("20260813", ["000300.CSI"], mode="dry-run")["status"])
        missing = self.worker(lambda c: SourceReply((), {"source": "offline"}, "missing")).run_once("20260814", ["000300.CSI"])
        self.assertEqual("", self.rows("SELECT last_valid_date FROM daily_update_items WHERE batch_id=?", (missing["batch_id"],))[0][0])
        attempts, locks = {"n": 0}, []
        def flaky(code):
            attempts["n"] += 1
            if attempts["n"] == 1:
                locks.append(self.worker(lambda other: reply(other)).run_once("20260814", ["000905.CSI"])["status"])
                return SourceReply((), {"source": "offline"}, "temporary")
            return reply(code)
        sleeps = []
        self.assertEqual("success", self.worker(flaky).run_retry_cycle("20260814", sleep=lambda seconds: sleeps.append(seconds))["status"])
        self.assertEqual(["locked"], locks)
        self.assertEqual([300], sleeps)
        self.assertEqual(0, self.rows("SELECT count(*) FROM daily_update_locks")[0][0])
        self.assertEqual(before, self.valuation_sentinel())

    def test_002_930903_metric_matrix_and_valuation_sentinels(self):
        valuation_before = self.valuation_sentinel()
        pr_metrics_before = self.rows("SELECT code,metric,value FROM index_metrics_daily WHERE code IN ('000922.CSI','H30269.CSI','399971.SZ') ORDER BY code,metric")
        self.assertEqual("success", self.worker(lambda c: reply(c)).run_once("20260814", self.five_codes)["status"])
        bad_identity = SourceReply(({"ts_code": "000922.CSI", "trade_date": "20260814", "close": 88.0},), {"source": "offline"})
        blocked = self.worker(lambda c: bad_identity).run_once("20260814", ["930903.CSI"])
        self.assertEqual("restricted", blocked["status"])
        self.assertEqual("hard_rejected_930903_variant", blocked["error_code"])
        self.assertEqual("930903.CSI", worker_module._provider_code("930903.CSI"))
        self.assertEqual(0, self.rows("SELECT count(*) FROM index_daily WHERE code='930903.CSI'")[0][0])
        self.assertEqual(valuation_before, self.valuation_sentinel())
        self.assertEqual(pr_metrics_before, self.rows("SELECT code,metric,value FROM index_metrics_daily WHERE code IN ('000922.CSI','H30269.CSI','399971.SZ') ORDER BY code,metric"))
        self.assertEqual(0, self.rows("SELECT count(*) FROM index_metrics_daily WHERE code IN ('000922.CSI','H30269.CSI','399971.SZ') AND metric IN ('DY','PE','PB','PS','PEG') AND quality_status='accepted'")[0][0])
        self.assertEqual([("000300.CSI", "PE", "accepted", "PR"), ("000905.CSI", "PB", "accepted", "PR")], self.rows("SELECT code,metric,quality_status,variant FROM index_metrics_daily WHERE code IN ('000300.CSI','000905.CSI') ORDER BY code"))
        self.assertEqual(0, self.rows("SELECT count(*) FROM index_catalog WHERE status='formal'")[0][0])

    def test_002_post_source_lease_renewal_failure_writes_no_price_or_receipt(self):
        original_renew = worker_module._renew_lock
        calls = {"count": 0}

        def fail_after_source(connection, owner_id, current, next_wait_seconds=0):
            calls["count"] += 1
            # The first renewal permits the fake source call.  The renewal after
            # that call fails, so its result must never reach persistent evidence.
            return calls["count"] == 1

        worker_module._renew_lock = fail_after_source
        try:
            result = self.worker(lambda c: reply(c)).run_once("20260814", ["000300.CSI"])
        finally:
            worker_module._renew_lock = original_renew
        self.assertEqual("blocked", result["status"])
        self.assertEqual("lease_renewal_failed", result["error_code"])
        self.assertEqual(0, self.rows("SELECT count(*) FROM index_daily WHERE code='000300.CSI' AND trade_date='20260814'")[0][0])
        self.assertEqual(0, self.rows("SELECT count(*) FROM source_receipt WHERE code='000300.CSI' AND trade_date='20260814'")[0][0])

    def test_002_legacy_metrics_are_preserved_without_gui_retagging(self):
        connection = runtime_connection(self.db)
        try:
            connection.execute(
                "INSERT INTO index_metrics_daily VALUES(?,?,?,?,?,?,?,?,?,?)",
                ("000300.CSI", "20260812", "PE", 11.0, "x", "legacy", "PR", "legacy", "t", "accepted"),
            )
        finally:
            connection.close()
        connection = runtime_connection(self.db)
        try:
            ensure_monitor_schema(connection)
        finally:
            connection.close()
        self.assertEqual(
            [("accepted", "PR")],
            self.rows("SELECT quality_status,variant FROM index_metrics_daily WHERE code='000300.CSI' AND trade_date='20260812'"),
        )


class DailyWorker005ReceiptTraceTest(unittest.TestCase):
    """DATA-P0-FIRST5-005: temporary SQLite only; no real source is contacted."""

    five_codes = ("000300.CSI", "000905.CSI", "000922.CSI", "H30269.CSI", "399971.SZ")

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db = Path(self.temp.name) / "guanlan_mvp.db"
        self.original_runtime = worker_module.RUNTIME_DB
        worker_module.RUNTIME_DB = self.db
        connection = runtime_connection(self.db)
        try:
            ensure_monitor_schema(connection)
            for code in self.five_codes:
                connection.execute(
                    "INSERT INTO index_catalog(code,name,category,subcategory,model,status) VALUES(?,?,?,?,?,?)",
                    (code, code, "test", "test", "monitor", "monitoring"),
                )
                connection.execute(
                    "INSERT INTO index_daily(code,trade_date,close,source,fetched_at,quality_status) VALUES(?,?,?,?,?,?)",
                    (code, "20260813", 99.0, "offline", "before", "accepted"),
                )
            connection.execute("CREATE TABLE valuation_daily(code TEXT, trade_date TEXT, score REAL)")
            connection.execute("INSERT INTO valuation_daily VALUES(?,?,?)", ("sentinel", "20200101", 1.0))
            connection.execute(
                """CREATE TABLE index_metrics_daily(
                       code TEXT,trade_date TEXT,metric TEXT,value REAL,unit TEXT,basis TEXT,
                       variant TEXT,source TEXT,fetched_at TEXT,quality_status TEXT,
                       PRIMARY KEY(code,trade_date,metric,source))"""
            )
            connection.executemany(
                "INSERT INTO index_metrics_daily VALUES(?,?,?,?,?,?,?,?,?,?)",
                [(code, "20260813", "PE", 1.0, "x", "seed", "NOT_APPLICABLE", "seed", "before", "restricted_legacy") for code in ("000922.CSI", "H30269.CSI", "399971.SZ")],
            )
        finally:
            connection.close()

    def tearDown(self):
        worker_module.RUNTIME_DB = self.original_runtime
        self.temp.cleanup()

    def worker(self, source):
        return OfflineDailyUpdateWorker(self.db, price_source=source, market_open=open_market, clock=lambda: NOW)

    def rows(self, sql, args=()):
        connection = runtime_connection(self.db)
        try:
            return [tuple(row) for row in connection.execute(sql, args).fetchall()]
        finally:
            connection.close()

    def test_005_first_five_receipts_join_same_batch_without_metrics_or_valuation(self):
        valuation_before = self.rows("SELECT code,trade_date,score FROM valuation_daily")
        metrics_before = self.rows("SELECT code,trade_date,metric,value,quality_status FROM index_metrics_daily ORDER BY code")
        result = self.worker(lambda code: reply(code)).run_once("20260814", self.five_codes)
        self.assertEqual("success", result["status"])
        linked = self.rows(
            """SELECT i.code,i.target_trade_date,i.status,r.canonical_code,r.provider_code,
                      r.target_trade_date,r.actual_data_date,r.variant,r.license_status,
                      r.batch_id,r.response_digest,i.receipt_digest
               FROM daily_update_items i JOIN source_receipt r
                 ON r.batch_id=i.batch_id AND r.canonical_code=i.code
                AND r.target_trade_date=i.target_trade_date AND r.response_digest=i.receipt_digest
               WHERE i.batch_id=? ORDER BY i.code""",
            (result["batch_id"],),
        )
        self.assertEqual(5, len(linked))
        for code, target, status, canonical, provider, receipt_target, actual, variant, license_status, batch_id, digest, item_digest in linked:
            self.assertIn(code, self.five_codes)
            self.assertEqual((target, "updated", code, target, target, "PR", "offline_test", result["batch_id"], digest), (target, status, canonical, receipt_target, actual, variant, license_status, batch_id, item_digest))
            self.assertEqual(worker_module._provider_code(code), provider)
        self.assertEqual(5, self.rows("SELECT count(*) FROM index_daily WHERE trade_date='20260814'")[0][0])
        self.assertEqual(valuation_before, self.rows("SELECT code,trade_date,score FROM valuation_daily"))
        self.assertEqual(metrics_before, self.rows("SELECT code,trade_date,metric,value,quality_status FROM index_metrics_daily ORDER BY code"))
        self.assertEqual(0, self.rows("SELECT count(*) FROM index_catalog WHERE status='formal'")[0][0])

    def test_005_migration_preserves_legacy_receipt_and_is_idempotent(self):
        connection = runtime_connection(self.db)
        try:
            connection.execute(
                "INSERT INTO source_receipt(code,trade_date,source,source_tier,fields,unit,variant,status,error_code,fetched_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
                ("legacy", "20200101", "legacy", "monitoring", "old", "old", "PR", "restricted", "", "before"),
            )
            ensure_monitor_schema(connection)
            ensure_monitor_schema(connection)
            columns = {row[1] for row in connection.execute("PRAGMA table_info(source_receipt)")}
            legacy = tuple(connection.execute("SELECT code,status,canonical_code,batch_id FROM source_receipt WHERE code='legacy'").fetchone())
        finally:
            connection.close()
        self.assertTrue({"canonical_code", "license_status", "api_or_file", "requested_fields", "returned_fields", "target_trade_date", "actual_data_date", "units", "parser_version", "batch_id"}.issubset(columns))
        self.assertEqual(("legacy", "restricted", None, None), legacy)

    def test_005_rejects_first_five_contract_violations_and_preserves_last_valid(self):
        cases = []
        wrong_provider = reply("000300.CSI")
        cases.append(("wrong_provider", "000300.CSI", SourceReply(({**wrong_provider.rows[0], "ts_code": "000922.CSI"},), wrong_provider.receipt)))
        wrong_target = reply("000905.CSI")
        cases.append(("wrong_target", "000905.CSI", SourceReply(({**wrong_target.rows[0], "trade_date": "20260813"},), wrong_target.receipt)))
        cases.append(("nan_close", "399971.SZ", reply("399971.SZ", float("nan"))))
        cases.append(("infinite_close", "399971.SZ", reply("399971.SZ", float("inf"))))
        cases.append(("nonpositive_close", "399971.SZ", reply("399971.SZ", 0)))
        forged = reply("930903.CSI")
        cases.append(("930903_not_000922", "930903.CSI", SourceReply(({**forged.rows[0], "ts_code": "000922.CSI"},), forged.receipt)))
        valuation_before = self.rows("SELECT code,trade_date,score FROM valuation_daily")
        for name, code, invalid_reply in cases:
            with self.subTest(name=name):
                result = self.worker(lambda _code, value=invalid_reply: value).run_once("20260814", [code])
                self.assertEqual(0, result["success_count"])
                self.assertEqual(0, self.rows("SELECT count(*) FROM index_daily WHERE code=? AND trade_date='20260814'", (code,))[0][0])
                if code == "930903.CSI":
                    self.assertEqual("restricted", result["status"])
                    self.assertEqual("hard_rejected_930903_variant", result["error_code"])
                    self.assertNotIn("batch_id", result)
                    continue
                item = self.rows("SELECT status,last_valid_date,receipt_digest FROM daily_update_items WHERE batch_id=? AND code=?", (result["batch_id"], code))[0]
                self.assertEqual("", item[1])
                self.assertTrue(item[2])
                receipt_count = self.rows(
                    "SELECT count(*) FROM source_receipt WHERE batch_id=? AND canonical_code=? AND target_trade_date='20260814' AND response_digest=?",
                    (result["batch_id"], code, item[2]),
                )[0][0]
                self.assertEqual(1, receipt_count)
        self.assertEqual(valuation_before, self.rows("SELECT code,trade_date,score FROM valuation_daily"))
        self.assertEqual(0, self.rows("SELECT count(*) FROM index_metrics_daily WHERE code IN ('000922.CSI','H30269.CSI','399971.SZ') AND quality_status='accepted'")[0][0])

    def test_005_injected_metadata_cannot_override_controlled_pr_or_units(self):
        tr_reply = reply("000922.CSI")
        unknown_units = reply("H30269.CSI")
        cases = (
            ("000922.CSI", SourceReply(tr_reply.rows, {**tr_reply.receipt, "variant": "TR"})),
            ("H30269.CSI", SourceReply(unknown_units.rows, {**unknown_units.receipt, "units": {"close": "unknown"}})),
        )
        for code, injected in cases:
            with self.subTest(code=code):
                result = self.worker(lambda _code, value=injected: value).run_once("20260814", [code])
                self.assertEqual("success", result["status"])
                row = self.rows("SELECT variant,units FROM source_receipt WHERE batch_id=? AND canonical_code=?", (result["batch_id"], code))[0]
                self.assertEqual("PR", row[0])
                self.assertIn('"close":"index_points"', row[1])


if __name__ == "__main__":
    unittest.main()
