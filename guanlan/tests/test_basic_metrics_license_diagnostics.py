"""Offline scheduled-path checks: diagnostics never grant data access."""
from contextlib import closing
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import Mock, patch

import basic_metrics_monitor as metrics
from license_evidence import LicenseVerdict
from tools.run_authorized_after_close_monitoring import collect_admitted_basic_metrics
from tools.scheduled_run_receipt import record_result

NOW = datetime(2026, 8, 20, 9, tzinfo=timezone.utc)
TARGET = "20260820"
CODES = ("000300.CSI", "000905.CSI")


class MetricLicenseDiagnosticsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db = Path(self.tmp.name) / "isolated-metrics.db"
        self.routes, error = metrics._load_admission()
        self.assertEqual(error, "")
        self.source = Mock(side_effect=AssertionError("source must not run"))
        self.token = self.enterContext(patch.object(metrics, "load_tushare_token", side_effect=AssertionError("credential must not run")))
        self.monitor = metrics.BasicMetricsMonitor(self.db, self.source, lambda: NOW)

    def assert_rejected(self, result, reason):
        self.assertEqual((result["status"], result["success_count"], result["fail_count"], result["error_code"]),
                         ("restricted", 0, 1, reason))
        with closing(sqlite3.connect(self.db)) as connection:
            self.assertEqual(connection.execute("SELECT error_code FROM metrics_update_items WHERE batch_id=?", (result["batch_id"],)).fetchall(), [(reason,)])
            self.assertEqual(connection.execute("SELECT status,success_count,fail_count,message FROM metrics_update_batches WHERE batch_id=?", (result["batch_id"],)).fetchall(), [("restricted", 0, 1, reason)])
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM source_receipt").fetchone()[0], 0)
        self.source.assert_not_called()
        self.token.assert_not_called()

    def test_fixed_denial_reasons_persist_from_exactly_one_preflight(self):
        for reason in ("license_unverified", "endpoint_license_unverified", "route_license_unverified", "metrics_route_not_admitted"):
            with self.subTest(reason=reason), patch.object(metrics, "metric_permit_verdict", return_value=LicenseVerdict("unverified", reason)) as verdict:
                result = self.monitor.run_once(TARGET, [CODES[0]])
                verdict.assert_called_once_with(CODES[0], NOW, self.routes)
                self.assert_rejected(result, reason)
        with closing(sqlite3.connect(self.db)) as connection:
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM index_metrics_daily").fetchone()[0], 0)

    def test_unknown_or_sensitive_reason_never_reaches_receipts(self):
        for reason in ("", None, [], {}, 10, "https://invalid.example/private", "E:/private/fixture", "not-safe\nfixture", "endpoint_license_unverified "):
            with self.subTest(kind=type(reason).__name__), patch.object(metrics, "metric_permit_verdict", return_value=LicenseVerdict("unverified", reason)) as verdict:
                result = self.monitor.run_once(TARGET, [CODES[0]])
                self.assert_rejected(result, "license_unverified")
                verdict.assert_called_once()

    def test_missing_evidence_id_still_denies_entitled_status(self):
        with patch.object(metrics, "metric_permit_verdict", return_value=LicenseVerdict("tushare_entitled", "")) as verdict:
            self.assert_rejected(self.monitor.run_once(TARGET, [CODES[0]]), "license_unverified")
            verdict.assert_called_once()

    def test_real_price_only_contract_still_cannot_issue_metrics_permit(self):
        for code in CODES:
            with self.subTest(code=code):
                permit, reason = metrics._preflight_permit(code, NOW, self.routes)
                self.assertIsNone(permit)
                self.assertEqual(reason, "endpoint_license_unverified")

    def test_legacy_adapter_evaluates_once_and_preserves_capability_binding(self):
        # A synthetic verdict tests unchanged construction, not live permission.
        with patch.object(metrics, "metric_permit_verdict", return_value=LicenseVerdict("tushare_entitled", "", "offline-fixture-only")) as verdict:
            permit = metrics._issue_permit(CODES[0], NOW, self.routes)
            verdict.assert_called_once()
            self.assertTrue(metrics._permit_allows(permit, CODES[0]))
            self.assertFalse(metrics._permit_allows(permit, CODES[1]))
            self.assertFalse(metrics._permit_allows(object(), CODES[0]))
            self.assertEqual(permit.provider_code, self.routes[CODES[0]]["provider_code"])
        self.source.assert_not_called()
        self.token.assert_not_called()

    def test_legacy_denial_and_unadmitted_early_exit_remain_compatible(self):
        with patch.object(metrics, "metric_permit_verdict", return_value=LicenseVerdict("unverified", "endpoint_license_unverified")) as verdict:
            self.assertIsNone(metrics._issue_permit(CODES[0], NOW, self.routes))
            verdict.assert_called_once()
            verdict.reset_mock()
            self.assertEqual(metrics._preflight_permit("399001.SZ", NOW, {}), (None, "metrics_route_not_admitted"))
            self.assertIsNone(metrics._issue_permit("399001.SZ", NOW, {}))
            verdict.assert_not_called()

    def test_each_index_keeps_its_own_reason_in_batch_and_aggregate(self):
        reasons = ("endpoint_license_unverified", "route_license_unverified")
        with patch.object(metrics, "metric_permit_verdict", side_effect=[LicenseVerdict("unverified", reason) for reason in reasons]) as verdict:
            result = self.monitor.run_once(TARGET, CODES)
            self.assertEqual(verdict.call_count, 2)
            self.assertEqual((result["status"], result["success_count"], result["fail_count"]), ("restricted", 0, 2))
            self.assertEqual(result["error_code"], reasons[0])
            for item, reason, code in zip(result["items"], reasons, CODES):
                self.assertEqual(item["code"], code)
                self.assert_rejected(item, reason)

    def test_denial_does_not_overwrite_preexisting_metric_values(self):
        with closing(sqlite3.connect(self.db)) as connection:
            metrics.ensure_metric_schema(connection)
            connection.execute("INSERT INTO index_metrics_daily(code,metric,trade_date,value,quality_status) VALUES(?,?,?,?,?)", (CODES[0], "PB", TARGET, 1.23, "offline-fixture"))
            connection.commit()
            before = connection.execute("SELECT * FROM index_metrics_daily").fetchall()
        with patch.object(metrics, "metric_permit_verdict", return_value=LicenseVerdict("unverified", "endpoint_license_unverified")):
            self.assert_rejected(self.monitor.run_once(TARGET, [CODES[0]]), "endpoint_license_unverified")
        with closing(sqlite3.connect(self.db)) as connection:
            self.assertEqual(connection.execute("SELECT * FROM index_metrics_daily").fetchall(), before)

    def test_scheduled_handoff_persists_exact_reason_without_retry(self):
        waits = []
        with patch.object(metrics, "metric_permit_verdict", return_value=LicenseVerdict("unverified", "endpoint_license_unverified")) as verdict:
            result = collect_admitted_basic_metrics({"status": "success", "success_count": 2, "fail_count": 0}, list(CODES), now=NOW, runner=self.monitor, sleeper=waits.append)
        self.assertEqual(verdict.call_count, 2)
        self.assertEqual(result["status"], "success")
        self.assertEqual(result["basic_metrics_monitoring"], "restricted")
        self.assertEqual(result["basic_metrics_error_code"], "endpoint_license_unverified")
        self.assertEqual(result["basic_metrics_attempt_count"], 1)
        self.assertEqual(result["basic_metrics_terminal_codes"], list(CODES))
        self.assertEqual(result["basic_metrics_completed_codes"], [])
        self.assertEqual(waits, [])
        receipt = record_result("offline-diagnostic-test", result, root=Path(self.tmp.name) / "receipts", now=NOW)
        saved = json.loads(receipt.read_text(encoding="utf-8"))["result"]
        self.assertEqual(saved["basic_metrics_error_code"], "endpoint_license_unverified")
        self.assertEqual(saved["basic_metrics_monitoring"], "restricted")
        self.assertEqual(saved["status"], "success")
        self.source.assert_not_called()
        self.token.assert_not_called()

    def test_terminal_endpoint_does_not_block_other_index_source_retry(self):
        runner = Mock()
        runner.run_once.side_effect = [
            {"status": "restricted", "items": [
                {"code": CODES[0], "status": "restricted", "error_code": "endpoint_license_unverified"},
                {"code": CODES[1], "status": "restricted", "error_code": "metrics_target_row_missing"}]},
            {"status": "success", "items": [{"code": CODES[1], "status": "success"}]},
        ]
        waits = []
        result = collect_admitted_basic_metrics({"status": "success"}, list(CODES), now=NOW, runner=runner, sleeper=waits.append)
        self.assertEqual([call.args[1] for call in runner.run_once.call_args_list], [list(CODES), [CODES[1]]])
        self.assertEqual(waits, [300])
        self.assertEqual(result["basic_metrics_monitoring"], "partial")
        self.assertEqual(result["basic_metrics_error_code"], "endpoint_license_unverified")
        self.assertEqual(result["basic_metrics_completed_codes"], [CODES[1]])

    def test_price_failure_stops_before_metric_preflight(self):
        with patch.object(metrics, "metric_permit_verdict") as verdict:
            result = collect_admitted_basic_metrics({"status": "delayed"}, list(CODES), now=NOW, runner=self.monitor)
        verdict.assert_not_called()
        self.assertEqual(result["basic_metrics_error_code"], "price_batch_not_success")
        self.assertFalse(self.db.exists())

    def test_test_mode_and_early_identity_rejection_do_not_evaluate_license(self):
        with patch.object(metrics, "metric_permit_verdict", side_effect=AssertionError("no licence call expected")) as verdict:
            self.assertEqual(self.monitor.run_once(TARGET, ["930903.CSI"])["error_code"], "hard_rejected_930903_variant")
            self.assertEqual(self.monitor.run_once(TARGET, ["399001.SZ"])["error_code"], "metrics_route_not_admitted")
            self.assertEqual(self.monitor.run_once(TARGET, [CODES[0]], mode="test")["error_code"], "price_receipt_required")
        verdict.assert_not_called()
        self.source.assert_not_called()
        self.token.assert_not_called()
