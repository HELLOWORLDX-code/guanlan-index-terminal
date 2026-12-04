import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tools.build_constituent_metric_candidate import DAILY_FIELDS, WEIGHT_FIELDS
from tools.build_fundamental_metric_candidate import BALANCE_FIELDS, INCOME_FIELDS, aggregate, select_pit, ttm_amount


def response(fields, rows):
    return json.dumps({"data": {"fields": list(fields), "items": rows}}).encode()


class FundamentalMetricCandidateTests(unittest.TestCase):
    def test_pit_version_and_ttm(self):
        rows = [["A", "20260401", "20260401", "20251231", "1", "1", 1000, 100, "1"],
                ["A", "20260820", "20260820", "20260630", "1", "1", 600, 40, "0"],
                ["A", "20260821", "20260821", "20260630", "1", "1", 650, 45, "1"],
                ["A", "20250820", "20250820", "20250630", "1", "1", 500, 30, "1"],
                ["A", "20260901", "20260901", "20260630", "1", "1", 999, 99, "1"]]
        self.assertEqual(select_pit(rows, "20260630", 7, "20260831")[7], 45)
        self.assertEqual(ttm_amount(rows, "20260831", 6), 1150)
        self.assertEqual(ttm_amount(rows, "20260831", 7), 115)

    def test_amount_aggregation_and_controls(self):
        members = [f"{n:06d}.SZ" for n in range(1, 301)]
        weights = response(WEIGHT_FIELDS, [["I", code, "20260831", 100 / 300] for code in members])
        daily = response(DAILY_FIELDS, [[code, "20260831", 10, 2, 5, 2, 1000] for code in members])
        incomes = {}
        balances = {}
        for code in members:
            incomes[code] = response(INCOME_FIELDS, [
                [code, "20260401", "20260401", "20251231", "1", "1", 2000000, 1000000, "1"],
                [code, "20260820", "20260820", "20260630", "1", "1", 1200000, 600000, "1"],
                [code, "20250820", "20250820", "20250630", "1", "1", 1200000, 600000, "1"]])
            balances[code] = response(BALANCE_FIELDS, [[code, "20260820", "20260820", "20260630", "1", "1", 5000000, "1"]])
        result = aggregate(weights, daily, incomes, balances, {"pe_ttm": 10, "pb": 2})
        self.assertAlmostEqual(result["candidateMetrics"]["pe_ttm"], 10)
        self.assertAlmostEqual(result["candidateMetrics"]["pb"], 2)
        self.assertAlmostEqual(result["candidateMetrics"]["ps_ttm"], 5)
        self.assertAlmostEqual(result["candidateMetrics"]["roe_ttm_percent"], 20)
        self.assertEqual(result["controlState"], "pe_pb_roe_passed_ps_reference_missing")
        self.assertFalse(result["desktopPublish"])

    def test_missing_statement_remains_missing_not_zero(self):
        self.assertIsNone(ttm_amount([], "20260831", 7))


if __name__ == "__main__": unittest.main()
