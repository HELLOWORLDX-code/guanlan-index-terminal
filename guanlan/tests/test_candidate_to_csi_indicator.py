import unittest

from tools.compare_candidate_to_csi_indicator import compare, relative_error


class CandidateToCsiIndicatorTest(unittest.TestCase):
    def test_reports_each_source_field_without_promoting_mapping(self):
        payload = {"metrics": {
            "pe_ttm": {"value": 10.0},
            "dividend_yield_ttm": {"value": 4.0},
        }, "indexWeightMetrics": {
            "pe_ttm": {"value": 12.0},
            "dividend_yield_ttm": {"value": 3.0},
        }}
        row = {"status": "candidate_only", "conflictingFields": [], "sourceValues": {
            "pe_total_shares": 10.0, "pe_index_shares": 12.0,
            "dp_total_shares": 4.0, "dp_index_shares": 3.0,
        }}
        result = compare(payload, row)
        self.assertEqual(result["peTtmVsSourcePercent"]["peTotalShares"], 0.0)
        self.assertEqual(result["dividendYieldTtmVsSourcePercent"]["dpTotalShares"], 0.0)
        self.assertGreater(result["peTtmVsSourcePercent"]["peIndexShares"], 0)
        self.assertEqual(result["indexWeightPeTtmVsSourcePercent"]["peIndexShares"], 0.0)

    def test_invalid_control_does_not_become_zero_error(self):
        self.assertIsNone(relative_error(10.0, 0.0))
        self.assertIsNone(relative_error(None, 10.0))


if __name__ == "__main__":
    unittest.main()
