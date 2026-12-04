import json
import unittest

from tools.build_uncontrolled_constituent_metric_candidate import aggregate_uncontrolled


def raw(fields, items):
    return json.dumps({"code": 0, "data": {"fields": fields, "items": items}}).encode()


class UncontrolledConstituentMetricCandidateTest(unittest.TestCase):
    def test_builds_candidate_without_release_or_control_claim(self):
        weights = raw(
            ["index_code", "con_code", "trade_date", "weight"],
            [["000905.SH", "000001.SZ", "20260831", 60.0],
             ["000905.SH", "600000.SH", "20260831", 40.0]],
        )
        daily = raw(
            ["ts_code", "trade_date", "pe_ttm", "pb", "ps_ttm", "dv_ttm", "total_mv"],
            [["000001.SZ", "20260901", 10.0, 1.0, 2.0, 4.0, 60.0],
             ["600000.SH", "20260901", 20.0, 2.0, 4.0, 2.0, 40.0]],
        )
        result = aggregate_uncontrolled("000905.CSI", weights, daily)
        self.assertAlmostEqual(result["metrics"]["pe_ttm"]["value"], 12.5)
        self.assertAlmostEqual(result["metrics"]["pb"]["value"], 1.25)
        self.assertAlmostEqual(result["metrics"]["ps_ttm"]["value"], 2.5)
        self.assertAlmostEqual(result["metrics"]["dividend_yield_ttm"]["value"], 3.2)
        self.assertAlmostEqual(result["indexWeightMetrics"]["pe_ttm"]["value"], 12.5)
        self.assertAlmostEqual(result["indexWeightMetrics"]["dividend_yield_ttm"]["value"], 3.2)
        self.assertEqual(result["controlState"], "independent_index_control_missing")
        self.assertEqual(result["formalValuation"], "disabled")
        self.assertFalse(result["desktopPublish"])
        self.assertNotIn("valuationLevel", result)

    def test_missing_constituent_fails_closed(self):
        weights = raw(
            ["index_code", "con_code", "trade_date", "weight"],
            [["000922.CSI", "000001.SZ", "20260831", 100.0]],
        )
        daily = raw(
            ["ts_code", "trade_date", "pe_ttm", "pb", "ps_ttm", "dv_ttm", "total_mv"],
            [["600000.SH", "20260901", 10.0, 1.0, 2.0, 4.0, 60.0]],
        )
        with self.assertRaisesRegex(ValueError, "candidate_daily_row_missing"):
            aggregate_uncontrolled("000922.CSI", weights, daily)

    def test_identity_outside_bounded_scope_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "identity_not_allowed"):
            aggregate_uncontrolled("930903.CSI", b"{}", b"{}")


if __name__ == "__main__":
    unittest.main()
