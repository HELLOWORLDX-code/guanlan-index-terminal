"""Derived financial arithmetic and evidence inheritance, offline only."""
from copy import deepcopy
import json
import math
import unittest
from unittest.mock import patch
from daily_valuation.derived_metrics import with_earnings_yield
from daily_valuation.chart import chart, series, load_config
from daily_valuation.registered_model import resolve_model


def row(day, pe, *, pit=False, current=True, definition="ttm-v1"):
    return dict(trade_date=day, pe_ttm=pe, pb=1.5, close_price=3000,
                valid_fields=json.dumps(["pe_ttm", "pb"] if pit else []),
                definition_key="pe_ttm:" + definition + "|pb:mrq", pit_verified=pit,
                current_valid_fields=["pe_ttm", "pb"] if current else [],
                current_field_definitions={"pe_ttm": definition, "pb": "mrq"},
                missing_reason='{}', data_source='fixture', source_date=day,
                updated_at=None, data_status='pending')


class EarningsYieldTests(unittest.TestCase):
    def test_reprojection_is_idempotent(self):
        for pit in (False, True):
            original = row("2026-08-31", 20, pit=pit)
            original["derived_fields"] = {"other": {"unit": "percent"}}
            once = with_earnings_yield(original)
            self.assertEqual(with_earnings_yield(once), once)
            self.assertEqual(once["derived_fields"]["other"], {"unit": "percent"})

    def test_reprojection_revokes_stale_child_evidence(self):
        cached = with_earnings_yield(row("2026-08-31", 20, pit=True))
        for invalid_value in (None, 0, -2):
            revised = with_earnings_yield({**cached, "pe_ttm": invalid_value})
            self.assertIsNone(revised["earnings_yield"])
            self.assertNotIn("earnings_yield", json.loads(revised["valid_fields"]))
            self.assertNotIn("earnings_yield", revised["current_valid_fields"])
            self.assertNotIn("earnings_yield", revised["current_field_definitions"])
            self.assertNotIn("earnings_yield:", revised["definition_key"])
        revoked = with_earnings_yield({**cached, "valid_fields": '[]',
                                      "current_valid_fields": []})
        self.assertEqual(revoked["earnings_yield"], 5)
        self.assertNotIn("earnings_yield", json.loads(revoked["valid_fields"]))
        self.assertNotIn("earnings_yield", revoked["current_valid_fields"])

    def test_reprojection_clears_resolved_child_reason(self):
        cached = with_earnings_yield(row("2026-08-31", None))
        recovered = with_earnings_yield({**cached, "pe_ttm": 20})
        self.assertNotIn("earnings_yield", json.loads(recovered["missing_reason"]))
        self.assertIn("earnings_yield", recovered["current_valid_fields"])

    def test_percent_unit_and_no_input_mutation(self):
        original = row("2026-08-31", 20)
        saved = deepcopy(original)
        derived = with_earnings_yield(original)
        self.assertEqual(derived["earnings_yield"], 5)
        self.assertEqual(original, saved)
        self.assertFalse(derived["derived_fields"]["earnings_yield"]["independentEvidence"])

    def test_invalid_input_never_becomes_zero_or_valid(self):
        for value in (None, 0, -1, True, "invalid", math.nan, math.inf, -math.inf, 1e-320):
            with self.subTest(value=value):
                derived = with_earnings_yield(row("2026-08-31", value, pit=True))
                self.assertIsNone(derived["earnings_yield"])
                self.assertNotIn("earnings_yield", json.loads(derived["valid_fields"]))
                self.assertNotIn("earnings_yield", derived["current_valid_fields"])

    def test_snapshot_does_not_grant_pit(self):
        derived = with_earnings_yield(row("2026-08-31", 20))
        self.assertFalse(derived["pit_verified"])
        self.assertNotIn("earnings_yield", json.loads(derived["valid_fields"]))
        self.assertIn("earnings_yield", derived["current_valid_fields"])

    def test_raw_value_without_parent_evidence_has_no_rank(self):
        rows = [with_earnings_yield(row(d, pe, current=False))
                for d, pe in (("2026-08-28", 10), ("2026-08-31", 20))]
        config = {**load_config(), "minSamples": 2}
        output = series(rows, "all", "current", config, {"earnings_yield": 1})
        self.assertTrue(all(r["percentiles"]["earnings_yield"] is None for r in output))

    def test_direction_ties_and_existing_model_weights(self):
        rows = [with_earnings_yield(row(d, pe)) for d, pe in
                (("2026-08-26", 10), ("2026-08-27", 20), ("2026-08-28", 20), ("2026-08-31", 40))]
        policy = resolve_model("000300.CSI")
        policy["minimumSamples"] = 2
        config = {**load_config(), "minSamples": 2, "compositePolicy": policy}
        output = series(rows, "all", "current", config, policy["weights"])
        values = [r["earnings_yield"] for r in rows]
        for raw, result in zip(rows, output):
            expected = 100 - sum(v <= raw["earnings_yield"] for v in values) * 100 / len(values)
            self.assertEqual(result["percentiles"]["earnings_yield"], expected)
            self.assertEqual(result["weightCoverage"], .78)
            self.assertEqual(result["effectiveWeights"], {"pe_ttm": 43/78, "pb": 35/78})
            self.assertEqual(result["excludedRedundantMetrics"], {"earnings_yield": "pe_ttm"})
            self.assertAlmostEqual(result["compositePercentile"],
                sum(result["percentiles"][m] * w for m, w in result["effectiveWeights"].items()))

    def test_adding_reciprocal_does_not_change_composite(self):
        original = [row(d, pe) for d, pe in
                    (("2026-08-26", 10), ("2026-08-27", 20), ("2026-08-28", 20), ("2026-08-31", 40))]
        policy = resolve_model("000300.CSI")
        policy["minimumSamples"] = 2
        config = {**load_config(), "minSamples": 2, "compositePolicy": policy}
        before = series(original, "all", "current", config, policy["weights"])
        after = series([with_earnings_yield(r) for r in original], "all", "current", config, policy["weights"])
        self.assertEqual([r["compositePercentile"] for r in before],
                         [r["compositePercentile"] for r in after])
        self.assertTrue(all(r["percentiles"]["earnings_yield"] is not None for r in after))

    def test_reciprocal_cannot_replace_missing_primary_evidence(self):
        rows = [with_earnings_yield(row(d, pe)) for d, pe in
                (("2026-08-28", 10), ("2026-08-31", 20))]
        for r in rows:
            r["current_valid_fields"].remove("pe_ttm")
        policy = resolve_model("000300.CSI")
        policy["minimumSamples"] = 2
        output = series(rows, "all", "current", {**load_config(), "minSamples": 2,
                        "compositePolicy": policy}, policy["weights"])
        self.assertTrue(all(r["compositePercentile"] is None for r in output))
        self.assertTrue(all("earnings_yield" not in r["effectiveWeights"] for r in output))

    def test_parent_definition_boundaries_are_preserved(self):
        rows = [with_earnings_yield(row(d, pe, definition=definition)) for d, pe, definition in
                (("2026-08-27", 10, "v1"), ("2026-08-28", 20, "v1"), ("2026-08-31", 40, "v2"))]
        output = series(rows, "all", "current", {**load_config(), "minSamples": 2}, {"earnings_yield": 1})
        self.assertEqual(output[-1]["sampleCounts"]["earnings_yield"], 1)
        self.assertIsNone(output[-1]["percentiles"]["earnings_yield"])

    def test_pit_prefix_invariant_and_missing_date(self):
        rows = [with_earnings_yield(row(d, pe, pit=True, current=False)) for d, pe in
                (("2026-08-26", 10), ("2026-08-27", 20), ("2026-08-28", None), ("2026-08-31", 5))]
        config = {**load_config(), "minSamples": 2}
        earlier = series(rows[:3], "all", "point_in_time", config, {"earnings_yield": 1})
        later = series(rows, "all", "point_in_time", config, {"earnings_yield": 1})
        self.assertEqual(earlier, later[:3])
        self.assertIsNone(later[2]["percentiles"]["earnings_yield"])
        self.assertEqual(len(later), 4)

    def test_chart_exposes_derived_metadata_without_unsupported_band(self):
        rows = [with_earnings_yield(row(d, pe)) for d, pe in
                (("2026-08-28", 10), ("2026-08-31", 20))]
        with patch("daily_valuation.chart.resolve", return_value=("000300.CSI", "fixture")), \
             patch("daily_valuation.chart.read_rows", return_value=rows), \
             patch("daily_valuation.chart.load_config", return_value={**load_config(), "minSamples": 2}), \
             patch("daily_valuation.chart.completeness", return_value={}):
            output = chart(None, "000300.CSI", dict(metric="earnings_yield", chartMode="raw",
                           calculationMode="current", percentilePeriod="all"))
        self.assertEqual(output["latestObservation"]["earningsYield"], 5)
        self.assertEqual(output["latest"]["metricValue"], 5)
        self.assertEqual(output["latest"]["derivedFields"]["earnings_yield"]["parent"], "pe_ttm")
        self.assertTrue(all(v is None for v in output["latest"]["bands"].values()))
        self.assertFalse(output["historicalAvailabilityVerified"])


if __name__ == "__main__":
    unittest.main()
