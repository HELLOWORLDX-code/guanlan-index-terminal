from __future__ import annotations

import unittest
import hashlib
import json
import tempfile
from pathlib import Path

from tools.build_daily_composite_metric_candidate import (
    build_candidate, finalize, ingest, manifest_index_code, prepare_days,
)


class DailyCompositeMetricCandidateTests(unittest.TestCase):
    def membership(self):
        return {"20260102": {"A", "B"}, "20260130": {"B", "C"}}

    def test_latest_prior_membership_is_used_without_future_leakage(self) -> None:
        days = prepare_days(self.membership(), ["20260105", "20260129", "20260130", "20260202"])
        self.assertEqual(days["20260129"].members, frozenset({"A", "B"}))
        self.assertEqual(days["20260130"].members, frozenset({"B", "C"}))
        self.assertEqual(days["20260202"].basis_date, "20260130")

    def test_stale_membership_does_not_create_daily_rows(self) -> None:
        days = prepare_days({"20260102": {"A"}}, ["20260212"], maximum_membership_age_days=40)
        self.assertEqual(days, {})

    def test_exact_day_harmonic_multiples_and_yield(self) -> None:
        days = prepare_days({"20260102": {"A", "B"}}, ["20260105"])
        ingest(days, "A", {"trade_date": "20260105", "total_mv": 60, "pe_ttm": 10,
                           "pb": 2, "ps_ttm": 4, "dv_ttm": 2})
        ingest(days, "B", {"trade_date": "20260105", "total_mv": 40, "pe_ttm": 20,
                           "pb": 4, "ps_ttm": 8, "dv_ttm": 4})
        row = finalize(days)[0]
        self.assertAlmostEqual(row["metrics"]["pe_ttm"]["value"], 12.5)
        self.assertAlmostEqual(row["metrics"]["pe_ttm_loss_adjusted"]["value"], 12.5)
        self.assertAlmostEqual(row["metrics"]["pb"]["value"], 2.5)
        self.assertAlmostEqual(row["metrics"]["ps_ttm"]["value"], 5.0)
        self.assertAlmostEqual(row["metrics"]["dividend_yield_ttm"]["value"], 2.8)

    def test_missing_values_stay_null_and_are_not_forward_filled(self) -> None:
        days = prepare_days({"20260102": {"A", "B"}}, ["20260105", "20260106"])
        ingest(days, "A", {"trade_date": "20260105", "total_mv": 60, "ps_ttm": None})
        ingest(days, "B", {"trade_date": "20260105", "total_mv": 40, "ps_ttm": 8})
        rows = finalize(days)
        self.assertIsNone(rows[0]["metrics"]["ps_ttm"]["value"])
        self.assertEqual(rows[0]["metrics"]["ps_ttm"]["coveragePercent"], 40.0)
        self.assertIsNone(rows[1]["metrics"]["ps_ttm"]["value"])
        self.assertEqual(rows[1]["presentConstituentCount"], 0)

    def test_zero_dividend_is_valid_but_zero_multiple_is_not(self) -> None:
        days = prepare_days({"20260102": {"A"}}, ["20260105"])
        ingest(days, "A", {"trade_date": "20260105", "total_mv": 100, "pe_ttm": 0,
                           "pb": 1, "ps_ttm": 2, "dv_ttm": 0})
        row = finalize(days)[0]
        self.assertIsNone(row["metrics"]["pe_ttm"]["value"])
        self.assertEqual(row["metrics"]["dividend_yield_ttm"]["value"], 0)

    def test_loss_adjusted_pe_includes_loss_making_members(self) -> None:
        days = prepare_days({"20260102": {"A", "B"}}, ["20260105"])
        ingest(days, "A", {"trade_date": "20260105", "total_mv": 80, "pe_ttm": 10})
        ingest(days, "B", {"trade_date": "20260105", "total_mv": 20, "pe_ttm": -20})
        row = finalize(days)[0]
        self.assertIsNone(row["metrics"]["pe_ttm"]["value"])
        self.assertAlmostEqual(row["metrics"]["pe_ttm_loss_adjusted"]["value"], 100 / 7)

    def test_nonmember_and_wrong_date_are_ignored(self) -> None:
        days = prepare_days({"20260102": {"A"}}, ["20260105"])
        ingest(days, "B", {"trade_date": "20260105", "total_mv": 100, "pb": 1})
        ingest(days, "A", {"trade_date": "20260106", "total_mv": 100, "pb": 1})
        row = finalize(days)[0]
        self.assertEqual(row["presentConstituentCount"], 0)
        self.assertIsNone(row["metrics"]["pb"]["value"])

    def test_generic_manifests_preserve_canonical_and_provider_identity(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            weight_rows = {
                "code": 0,
                "data": {"fields": ["index_code", "con_code", "trade_date", "weight"],
                         "items": [["000016.SH", "A.SH", "20260102", 100.0]]},
            }
            daily_rows = {
                "code": 0,
                "data": {"fields": ["ts_code", "trade_date", "pe_ttm", "pb", "ps_ttm", "dv_ttm", "total_mv"],
                         "items": [["A.SH", "20260105", 10.0, 1.0, 2.0, 3.0, 100.0]]},
            }
            weight_file = root / "weight.json"
            daily_file = root / "daily.json"
            weight_file.write_text(json.dumps(weight_rows), encoding="utf-8")
            daily_file.write_text(json.dumps(daily_rows), encoding="utf-8")
            artifact = lambda path, api, fields: {
                "file": path.name, "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
                "api": api, "fields": fields, "scope": "A.SH",
            }
            weight_manifest = root / "weight-manifest.json"
            daily_manifest = root / "daily-manifest.json"
            weight_manifest.write_text(json.dumps({
                "indexCode": "000016.SH", "collectionState": "complete_index_weight_history_candidate",
                "formalValuation": "disabled", "desktopPublish": False,
                "artifacts": [artifact(weight_file, "index_weight", weight_rows["data"]["fields"])],
            }), encoding="utf-8")
            daily_manifest.write_text(json.dumps({
                "indexCode": "000016.SH", "collectionState": "complete_historical_constituent_daily_basic_candidate",
                "formalValuation": "disabled", "desktopPublish": False,
                "artifacts": [artifact(daily_file, "daily_basic", daily_rows["data"]["fields"])],
            }), encoding="utf-8")

            self.assertEqual(manifest_index_code(weight_manifest, daily_manifest), "000016.SH")
            result = build_candidate(weight_manifest, daily_manifest, ["20260105"])
            self.assertEqual(result["indexCode"], "000016.SH")
            self.assertEqual(result["providerIndexCode"], "000016.SH")
            self.assertEqual(result["items"][0]["metrics"]["ps_ttm"]["value"], 2.0)

    def test_mismatched_manifest_identity_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            weight = root / "weight.json"
            daily = root / "daily.json"
            weight.write_text(json.dumps({"indexCode": "000016.SH"}), encoding="utf-8")
            daily.write_text(json.dumps({"indexCode": "000905.CSI"}), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "candidate_manifest_identity_invalid"):
                manifest_index_code(weight, daily)


if __name__ == "__main__":
    unittest.main()
