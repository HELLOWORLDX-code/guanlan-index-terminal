import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tools.build_loss_adjusted_pe_candidate import (INCOME_FIELDS, aggregate_loss_adjusted_pe,
                                                     select_statement, ttm_profit)
from tools.build_constituent_metric_candidate import DAILY_FIELDS, WEIGHT_FIELDS


def response(fields, rows):
    return json.dumps({"data": {"fields": list(fields), "items": rows}}).encode()


class LossAdjustedPeCandidateTests(unittest.TestCase):
    def test_pit_ttm_prefers_corrected_public_version(self):
        def row(ann, end, profit, update="1"):
            return ["B", ann, ann, end, "1", "1", 1, profit, update]
        rows = [row("20260401", "20251231", 100), row("20260820", "20260630", -20, "0"),
                row("20260821", "20260630", -25, "1"), row("20250820", "20250630", 30),
                row("20260901", "20260630", -99, "1")]
        self.assertEqual(select_statement(rows, "20260630", "20260831")[7], -25)
        self.assertEqual(ttm_profit(rows, "20260831")["value"], 45)

    def test_loss_profit_enters_denominator_and_passes_control(self):
        weights = response(WEIGHT_FIELDS, [["I", "A", "20260831", 50], ["I", "B", "20260831", 50]])
        daily = response(DAILY_FIELDS, [["A", "20260831", 10, 1, 1, 1, 1000],
                                        ["B", "20260831", None, 1, 1, 1, 500]])
        rows = [["B", "20260401", "20260401", "20251231", "1", "1", 1, -100000, "1"],
                ["B", "20260820", "20260820", "20260630", "1", "1", 1, -50000, "1"],
                ["B", "20250820", "20250820", "20250630", "1", "1", 1, -20000, "1"]]
        result = aggregate_loss_adjusted_pe(weights, daily, {"B": response(INCOME_FIELDS, rows)}, 1500 / 87)
        self.assertAlmostEqual(result["candidatePeTtm"], 1500 / 87)
        self.assertEqual(result["recoveredTtmCount"], 1)
        self.assertEqual(result["controlState"], "passed")
        self.assertFalse(result["desktopPublish"])

    def test_missing_period_fails_closed(self):
        self.assertEqual(ttm_profit([], "20260831")["state"], "required_period_missing")


if __name__ == "__main__": unittest.main()
