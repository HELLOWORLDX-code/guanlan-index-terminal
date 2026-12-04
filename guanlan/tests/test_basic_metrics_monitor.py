"""Token-free, temporary-SQLite checks for the basic-metrics monitor."""
from __future__ import annotations

import sqlite3
import tempfile
import unittest
from contextlib import closing
from datetime import datetime
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import basic_metrics_monitor as metrics


TARGET = "20260820"
NOW = datetime(2026, 8, 20, 17, 0, 0)
PROVIDERS = {"000300.CSI": "000300.SH", "000905.CSI": "000905.SH"}


class BasicMetricsMonitorTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tempdir = tempfile.TemporaryDirectory()
        self.db = Path(self.tempdir.name) / "metrics.db"
        self.calls: list[str] = []

    def tearDown(self) -> None:
        self.tempdir.cleanup()
        self.assertFalse(Path(self.tempdir.name).exists())

    def _seed_price(self, code: str, batch_status: str = "success", item_status: str = "updated") -> None:
        connection = sqlite3.connect(self.db)
        try:
            metrics.ensure_metric_schema(connection)
            provider = PROVIDERS[code]
            connection.execute(
                """INSERT INTO source_receipt(code,trade_date,source,source_tier,fields,unit,variant,response_digest,status,error_code,fetched_at,provider_code,canonical_code,license_status,api_or_file,requested_fields,returned_fields,target_trade_date,actual_data_date,units,parser_version,batch_id)
                   VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (code, TARGET, "Tushare", "tushare", "[]", "{}", "PR", f"price-{code}", "accepted", "", "2026-08-20T17:00:00", provider, code, "offline_test", "index_daily", "[]", "[]", TARGET, TARGET, "{}", "test", f"price-batch-{code}"),
            )
            connection.execute("INSERT INTO daily_update_batches(batch_id,target_trade_date,started_at,ended_at,status,mode,success_count,fail_count,message) VALUES(?,?,?,?,?,?,?,?,?)", (f"price-batch-{code}", TARGET, "2026-08-20T17:00:00", "2026-08-20T17:01:00", batch_status, "scheduled", 1, 0, ""))
            connection.execute("INSERT INTO daily_update_items(batch_id,code,target_trade_date,status,attempt_count,last_valid_date,next_retry_at,error_code,receipt_digest,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?)", (f"price-batch-{code}", code, TARGET, item_status, 1, TARGET, None, "", f"price-{code}", "2026-08-20T17:01:00"))
            connection.commit()
        finally:
            connection.close()

    def _source(self, code: str, target: str, permit: object) -> metrics.MetricSourceReply:
        self.calls.append(code)
        return metrics.MetricSourceReply(({
            "ts_code": PROVIDERS[code], "trade_date": target, "pe": 12.5,
            "pe_ttm": 11.75, "pb": 1.36,
        },))

    def _monitor(self, source=None) -> metrics.BasicMetricsMonitor:
        return metrics.BasicMetricsMonitor(self.db, source or self._source, lambda: NOW)

    def test_two_admitted_routes_append_three_monitoring_fields_each(self) -> None:
        self._seed_price("000300.CSI")
        self._seed_price("000905.CSI")
        result = self._monitor().run_once(TARGET, ["000300.CSI", "000905.CSI"], mode="test")
        self.assertEqual(result["status"], "success")
        self.assertEqual(result["success_count"], 2)
        connection = sqlite3.connect(self.db)
        try:
            rows = connection.execute("SELECT code,metric,quality_status,variant,basis FROM index_metrics_daily ORDER BY code,metric").fetchall()
            self.assertEqual([row[:2] for row in rows], [("000300.CSI", "PB"), ("000300.CSI", "PE"), ("000300.CSI", "PE_TTM"), ("000905.CSI", "PB"), ("000905.CSI", "PE"), ("000905.CSI", "PE_TTM")])
            self.assertTrue(all(row[2:] == ("accepted", "PR", "source_defined_monitoring") for row in rows))
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM source_receipt WHERE api_or_file='index_dailybasic' AND status='accepted'").fetchone()[0], 2)
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM sqlite_master WHERE type='table' AND name='valuation_daily'").fetchone()[0], 0)
        finally:
            connection.close()

    def test_price_receipt_is_required_before_metric_source_call(self) -> None:
        result = self._monitor().run_once(TARGET, ["000300.CSI"], mode="test")
        self.assertEqual(result["status"], "restricted")
        self.assertEqual(result["error_code"], "price_receipt_required")
        self.assertEqual(self.calls, [])
        connection = sqlite3.connect(self.db)
        try:
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM index_metrics_daily").fetchone()[0], 0)
        finally:
            connection.close()

    def test_missing_first_index_does_not_starve_second_index(self) -> None:
        self._seed_price("000300.CSI")
        self._seed_price("000905.CSI")
        def source(code, target, permit):
            if code == "000300.CSI":
                self.calls.append(code)
                return metrics.MetricSourceReply(())
            return self._source(code, target, permit)
        result = self._monitor(source).run_once(TARGET, PROVIDERS, mode="test")
        self.assertEqual(self.calls, list(PROVIDERS))
        self.assertEqual((result["status"], result["success_count"], result["fail_count"]), ("partial", 1, 1))
        with closing(sqlite3.connect(self.db)) as connection:
            rows = connection.execute("SELECT m.code,m.unit,m.units,b.status FROM index_metrics_daily m JOIN metrics_update_batches b ON b.batch_id=m.batch_id").fetchall()
            self.assertEqual(rows, [("000905.CSI", "ratio_x", "ratio_x", "success")] * 3)

    def test_unclosed_price_batch_cannot_seed_metric_monitoring(self) -> None:
        self._seed_price("000300.CSI", batch_status="running")
        result = self._monitor().run_once(TARGET, ["000300.CSI"], mode="test")
        self.assertEqual((result["status"], result["error_code"]), ("restricted", "price_receipt_required"))
        self.assertEqual(self.calls, [])
    def test_invalid_pb_rolls_back_receipt_and_all_metric_fields(self) -> None:
        self._seed_price("000300.CSI")
        def invalid(code: str, target: str, permit: object) -> metrics.MetricSourceReply:
            return metrics.MetricSourceReply(({"ts_code": PROVIDERS[code], "trade_date": target, "pe": 12, "pe_ttm": 11, "pb": 0},))
        result = self._monitor(invalid).run_once(TARGET, ["000300.CSI"], mode="test")
        self.assertEqual((result["status"], result["error_code"]), ("exception", "metrics_numeric_invalid"))
        connection = sqlite3.connect(self.db)
        try:
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM index_metrics_daily").fetchone()[0], 0)
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM source_receipt WHERE api_or_file='index_dailybasic'").fetchone()[0], 0)
        finally:
            connection.close()

    def test_duplicate_same_day_never_overwrites_accepted_field_or_receipt(self) -> None:
        self._seed_price("000300.CSI")
        self.assertEqual(self._monitor().run_once(TARGET, ["000300.CSI"], mode="test")["status"], "success")
        connection = sqlite3.connect(self.db)
        try:
            baseline = connection.execute("SELECT metric,value,receipt_digest,batch_id FROM index_metrics_daily ORDER BY metric").fetchall()
            receipts = connection.execute("SELECT COUNT(*) FROM source_receipt WHERE api_or_file='index_dailybasic'").fetchone()[0]
        finally:
            connection.close()
        def changed(code: str, target: str, permit: object) -> metrics.MetricSourceReply:
            raise AssertionError('verified existing values must not fetch again')
        result = self._monitor(changed).run_once(TARGET, ["000300.CSI"], mode="test")
        self.assertEqual((result["status"], result["reused_count"]), ("success", 1))
        connection = sqlite3.connect(self.db)
        try:
            self.assertEqual(connection.execute("SELECT metric,value,receipt_digest,batch_id FROM index_metrics_daily ORDER BY metric").fetchall(), baseline)
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM source_receipt WHERE api_or_file='index_dailybasic'").fetchone()[0], receipts)
        finally:
            connection.close()

    def test_hard_reject_and_unadmitted_code_never_call_source(self) -> None:
        self.assertEqual(self._monitor().run_once(TARGET, ["930903.CSI"], mode="test")["error_code"], "hard_rejected_930903_variant")
        self.assertEqual(self._monitor().run_once(TARGET, ["000922.CSI"], mode="test")["error_code"], "metrics_route_not_admitted")
        self.assertEqual(self.calls, [])

    def test_expanded_admission_cannot_borrow_first_five_route_license(self) -> None:
        routes = {
            "000001.SH": {
                "canonical_code": "000001.SH",
                "provider_code": "000001.SH",
                "variant": "PR",
            }
        }
        self.assertIsNone(metrics._issue_permit("000001.SH", NOW, routes))

    def test_metric_routes_fail_closed_without_endpoint_license(self) -> None:
        routes, error = metrics._load_admission()
        self.assertEqual(error, "")
        for code in PROVIDERS:
            verdict = metrics.metric_permit_verdict(code, NOW, routes)
            self.assertEqual(verdict.license_status, "unverified")
            self.assertEqual(verdict.reason, "endpoint_license_unverified")
            permit = metrics._issue_permit(code, NOW, routes)
            self.assertIsNone(permit)

    def test_unadmitted_metric_route_has_precise_preflight_reason(self) -> None:
        verdict = metrics.metric_permit_verdict("399001.SZ", NOW, {})
        self.assertEqual(verdict.license_status, "unverified")
        self.assertEqual(verdict.reason, "metrics_route_not_admitted")

    def test_naked_adapter_stops_before_token_lookup_or_network(self) -> None:
        original = metrics.load_tushare_token
        try:
            metrics.load_tushare_token = lambda: (_ for _ in ()).throw(AssertionError("token lookup forbidden"))
            reply = metrics.tushare_dailybasic_source("000300.CSI", TARGET)
        finally:
            metrics.load_tushare_token = original
        self.assertEqual(reply.error_code, "metrics_preflight_required")


if __name__ == "__main__":
    unittest.main()
