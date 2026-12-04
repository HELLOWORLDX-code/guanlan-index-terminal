"""Offline contract checks for the disabled index-dailybasic metrics candidate."""

from __future__ import annotations

import json
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
ADMISSION = ROOT / "data" / "index_dailybasic_metrics_admission.v1.json"


class IndexDailybasicMetricsAdmissionTests(unittest.TestCase):
    def setUp(self) -> None:
        # The immutable admission contract is intentionally UTF-8 with a BOM
        # so Windows PowerShell can inspect it reliably.  ``utf-8-sig`` keeps
        # this test aligned with the production loader, which verifies the raw
        # bytes first and then parses the BOM-aware JSON payload.
        self.body = json.loads(ADMISSION.read_text(encoding="utf-8-sig"))

    def test_contract_is_disabled_and_formal_valuation_stays_closed(self) -> None:
        self.assertEqual(
            set(self.body),
            {
                "schema_version",
                "purpose",
                "provider",
                "capability",
                "routes",
                "unsupported_first5",
                "formal_valuation",
                "hard_reject_code_variants",
            },
        )
        self.assertEqual(self.body["schema_version"], "metrics-source-admission-v1")
        self.assertEqual(
            self.body["capability"]["production_status"],
            "monitoring_only_pending_e2e_receipt",
        )
        self.assertFalse(self.body["formal_valuation"]["enabled"])

    def test_only_documented_and_locally_probed_candidates_are_registered(self) -> None:
        routes = self.body["routes"]
        self.assertEqual(
            {route["canonical_code"] for route in routes},
            {"000300.CSI", "000905.CSI"},
        )
        self.assertEqual(
            {route["provider_code"] for route in routes},
            {"000300.SH", "000905.SH"},
        )
        self.assertTrue(all(route["variant"] == "PR" for route in routes))
        # A route may be a monitoring candidate only.  It still cannot run
        # without a valid local licence receipt and an accepted price receipt,
        # and it never opens formal valuation.
        self.assertTrue(all(route["metrics_write_enabled"] is True for route in routes))

    def test_required_fields_and_units_are_exact(self) -> None:
        expected_fields = ["ts_code", "trade_date", "pe", "pe_ttm", "pb"]
        expected_units = {
            "ts_code": "provider_identifier",
            "trade_date": "yyyymmdd",
            "pe": "ratio_x",
            "pe_ttm": "ratio_x",
            "pb": "ratio_x",
            "turnover_rate": "percent",
        }
        for route in self.body["routes"]:
            self.assertEqual(route["required_fields"], expected_fields)
            self.assertEqual(route["optional_fields"], ["turnover_rate"])
            self.assertEqual(route["units"], expected_units)

    def test_noncovered_first_five_and_930903_remain_blocked(self) -> None:
        self.assertEqual(
            {item["canonical_code"] for item in self.body["unsupported_first5"]},
            {"000922.CSI", "H30269.CSI", "399971.SZ"},
        )
        rejected = set(self.body["hard_reject_code_variants"])
        self.assertIn("930903.CSI", rejected)
        all_codes = {route["canonical_code"] for route in self.body["routes"]}
        all_codes.update(item["canonical_code"] for item in self.body["unsupported_first5"])
        self.assertNotIn("930903.CSI", all_codes)

    def test_transport_is_fixed_https_post_without_proxy_or_redirect(self) -> None:
        self.assertEqual(
            self.body["provider"]["transport"],
            {
                "scheme": "https",
                "host": "api.tushare.pro",
                "port": 443,
                "method": "POST",
                "allow_proxy": False,
                "allow_redirects": False,
            },
        )


if __name__ == "__main__":
    unittest.main()
