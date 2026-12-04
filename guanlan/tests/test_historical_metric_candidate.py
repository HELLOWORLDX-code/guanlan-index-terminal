from __future__ import annotations

import unittest

from tools.build_historical_metric_candidate import aggregate_snapshot, pit_ttm_profit, loss_adjusted_pe


class HistoricalMetricCandidateTests(unittest.TestCase):
    def test_harmonic_multiples_and_arithmetic_yield(self) -> None:
        result = aggregate_snapshot(
            [("A", 60.0), ("B", 40.0)],
            {"A": {"pe_ttm": 10.0, "pb": 2.0, "ps_ttm": 4.0, "dv_ttm": 2.0, "total_mv": 60.0},
             "B": {"pe_ttm": 20.0, "pb": 4.0, "ps_ttm": 8.0, "dv_ttm": 4.0, "total_mv": 40.0}},
        )
        self.assertAlmostEqual(result["pe_ttm"]["value"], 12.5)
        self.assertAlmostEqual(result["pb"]["value"], 2.5)
        self.assertAlmostEqual(result["ps_ttm"]["value"], 5.0)
        self.assertAlmostEqual(result["dividend_yield_ttm"]["value"], 2.8)
        self.assertEqual(result["pb"]["coveragePercent"], 100.0)

    def test_missing_values_are_not_zero_and_weights_renormalize(self) -> None:
        result = aggregate_snapshot(
            [("A", 60.0), ("B", 40.0)],
            {"A": {"pe_ttm": None, "pb": 2.0, "ps_ttm": 0, "dv_ttm": None, "total_mv": 60.0},
             "B": {"pe_ttm": 20.0, "pb": 4.0, "ps_ttm": 8.0, "dv_ttm": 4.0, "total_mv": 40.0}},
        )
        self.assertEqual(result["pe_ttm"]["value"], 20.0)
        self.assertEqual(result["pe_ttm"]["coveragePercent"], 40.0)
        self.assertEqual(result["ps_ttm"]["value"], 8.0)
        self.assertEqual(result["dividend_yield_ttm"]["value"], 4.0)

    def test_invalid_weight_total_fails_closed(self) -> None:
        with self.assertRaisesRegex(ValueError, "weight_total"):
            aggregate_snapshot([("A", 50.0)], {"A": {"pb": 1.0}})

    def test_pit_ttm_never_uses_future_publication(self) -> None:
        def row(ann: str, end: str, profit: float, update: str = "1") -> list[object]:
            return ["A", ann, ann, end, "1", "1", 0.0, profit, update]
        rows = [row("20260401", "20251231", 100.0), row("20260430", "20260331", 30.0),
                row("20250430", "20250331", 20.0), row("20260901", "20260630", 999.0)]
        result = pit_ttm_profit(rows, "20260531")
        self.assertEqual(result["value"], 110.0)
        self.assertTrue(all(day <= "20260531" for day in result["publicationDates"]))

    def test_loss_adjusted_pe_recovers_missing_multiple(self) -> None:
        rows = [["B", "20260401", "20260401", "20251231", "1", "1", 0.0, -100000.0, "1"]]
        result = loss_adjusted_pe(
            [("A", 50.0), ("B", 50.0)],
            {"A": {"total_mv": 1000.0, "pe_ttm": 10.0},
             "B": {"total_mv": 500.0, "pe_ttm": None}}, {"B": rows}, "20260831")
        self.assertAlmostEqual(result["value"], 1500.0 / 90.0)
        self.assertEqual(result["recoveredTtmCount"], 1)


if __name__ == "__main__":
    unittest.main()
