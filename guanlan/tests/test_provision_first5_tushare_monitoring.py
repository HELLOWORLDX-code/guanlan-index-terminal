"""Offline regression tests for first-five local license re-provisioning."""
from __future__ import annotations

import shutil
import sys
import tempfile
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

import provision_first5_tushare_monitoring as provision
from license_evidence import verify_first5_tushare_license_bundle


class FirstFiveProvisionerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tempdir = tempfile.TemporaryDirectory()
        self.root = Path(self.tempdir.name)
        self.original = (provision.ROUTES, provision.BUNDLE, provision.TEMPLATES, provision.ACTIVE, provision.load_tushare_token, provision._request)
        data = self.root / "data"
        data.mkdir()
        provision.ROUTES = Path(self.original[0])
        provision.BUNDLE = data / "first5_tushare_license_bundle.v1.json"
        shutil.copy2(Path(self.original[1]), provision.BUNDLE)
        provision.TEMPLATES = data / "license_evidence_templates"
        provision.ACTIVE = data / "license_evidence_active"

    def tearDown(self) -> None:
        provision.ROUTES, provision.BUNDLE, provision.TEMPLATES, provision.ACTIVE, provision.load_tushare_token, provision._request = self.original
        root = self.root
        self.tempdir.cleanup()
        self.assertFalse(root.exists(), "temporary evidence files must be removable on Windows")

    def test_activation_is_explicit_and_generated_bundle_is_monitoring_only(self) -> None:
        self.assertEqual(provision.main([]), 2)
        calls: list[str] = []
        provision.load_tushare_token = lambda: "opaque-local-test-token"

        def fake_request(api_name: str, _params: object, fields: tuple[str, ...], _token: str):
            calls.append(api_name)
            if api_name == "trade_cal":
                return list(fields), [["20260814", "1"]], "a" * 64
            return list(fields), [["000300.CSI", "20260814", 1, 1, 0, 1, 1]], "b" * 64

        provision._request = fake_request
        result = provision.provision(effective_days=30)
        self.assertEqual(calls, ["trade_cal", "index_daily"])
        self.assertEqual(result["status"], "activated")
        self.assertEqual(result["formal_valuation"], "disabled")
        verdict = verify_first5_tushare_license_bundle(provision.ROUTES, provision.BUNDLE)
        self.assertEqual(verdict.license_status, "tushare_entitled")
        self.assertTrue(provision.ACTIVE.exists())
        self.assertEqual(len(list(provision.ACTIVE.glob("*.json"))), 4)

    def test_existing_entitlement_is_idempotent_without_reading_a_token_or_calling_a_provider(self) -> None:
        provision.load_tushare_token = lambda: "opaque-local-test-token"

        def fake_request(api_name: str, _params: object, fields: tuple[str, ...], _token: str):
            if api_name == "trade_cal":
                return list(fields), [["20260814", "1"]], "a" * 64
            return list(fields), [["000300.CSI", "20260814", 1, 1, 0, 1, 1]], "b" * 64

        provision._request = fake_request
        first = provision.provision(effective_days=30)
        self.assertEqual(first["status"], "activated")
        provision.load_tushare_token = lambda: (_ for _ in ()).throw(AssertionError("token must not be read"))
        provision._request = lambda *_args: (_ for _ in ()).throw(AssertionError("provider must not be called"))
        second = provision.provision(effective_days=30)
        self.assertEqual(second["status"], "already_active")
        self.assertEqual(second["formal_valuation"], "disabled")


if __name__ == "__main__":
    unittest.main()
