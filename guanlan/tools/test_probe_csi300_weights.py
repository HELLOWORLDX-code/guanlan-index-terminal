"""Synthetic parser fixtures only; never admitted to the research database."""
from datetime import date
import unittest
from probe_csi300_weights import HEADERS, validate


class WeightsTests(unittest.TestCase):
    def rows(self):
        return [['20260731', '000300', '沪深300', 'CSI 300', f'{i:06}',
                 f'测试{i}', f'Test {i}', '深圳证券交易所', 'Shenzhen Stock Exchange',
                 0.333 if i < 299 else 0.433] for i in range(300)]

    def test_complete_snapshot_preserves_date_and_weights(self):
        result = validate(HEADERS, self.rows(), date(2026, 8, 31))
        self.assertEqual(result['asOf'], '2026-07-31')
        self.assertAlmostEqual(result['weightSumPercent'], 100)
        self.assertEqual(result['memberCount'], 300)
        self.assertFalse(result['dailyWeights'])
        self.assertFalse(result['valuationEnabled'])

    def test_rejects_incomplete(self):
        with self.assertRaises(ValueError):
            validate(HEADERS, self.rows()[:-1], date(2026, 8, 31))

    def test_rejects_mutated_records(self):
        cases = [(1, '000905'), (0, '20260801'), (0, '20270901'),
                 (4, '000000'), (4, 'abc'), (7, '未知交易所'), (5, ''),
                 (9, float('nan')), (9, float('inf')), (9, 0),
                 (9, -1), (9, True), (9, 50)]
        for column, value in cases:
            with self.subTest(column=column, value=value):
                rows = self.rows()
                rows[1][column] = value
                with self.assertRaises(ValueError):
                    validate(HEADERS, rows, date(2026, 8, 31))

    def test_header_exact(self):
        with self.assertRaises(ValueError):
            validate(HEADERS[:-1] + ['weight'], self.rows(), date(2026, 8, 31))


if __name__ == '__main__':
    unittest.main()
