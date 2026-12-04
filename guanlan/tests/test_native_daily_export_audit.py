import csv
import io
import unittest

from tools.verify_native_daily_export import verify_csv, NUMBERS, CONTEXT


class NativeExportAuditTests(unittest.TestCase):
    def setUp(self):
        self.response = dict.fromkeys(CONTEXT, 'fixture')
        self.original = {**dict.fromkeys(NUMBERS), 'tradeDate': '2024-01-02',
                         'closePrice': 1234.5678912345, 'pb': 1.23,
                         'percentiles': {'pb': 42.5}, 'bands': {'q10': 100}}
        self.row = {**self.response, 'tradeDate': self.original['tradeDate'],
                    **{k: '' if self.original[k] is None else str(self.original[k]) for k in NUMBERS}}
        self.row.update({k+'_expensivePercentile': '' for k in ('pe_ttm', 'pe_lyr', 'pb', 'ps_ttm', 'dividend_yield')})
        self.row['pb_expensivePercentile'] = '42.5'
        self.row.update({'band_'+k: '' for k in ('q10', 'q30', 'q50', 'q70', 'q90')})
        self.row['band_q10'] = '100'

    def output(self, rows):
        result = io.StringIO()
        writer = csv.DictWriter(result, fieldnames=self.row)
        writer.writeheader()
        writer.writerows(rows)
        return result.getvalue()

    def test_correct_roundtrip(self):
        self.assertEqual(verify_csv(self.output([self.row]), self.response, [self.original]), 22)

    def test_mutated_values_rejected(self):
        for field, wrong in [('tradeDate', '2024-01-03'), ('closePrice', '1234.56'),
                             ('peTtm', '0'), ('pb', ''), ('pb_expensivePercentile', '57.5'),
                             ('band_q10', '101'), ('calculationMode', 'current')]:
            with self.subTest(field=field), self.assertRaises(AssertionError):
                verify_csv(self.output([{**self.row, field: wrong}]), self.response, [self.original])

    def test_missing_row_rejected(self):
        with self.assertRaises(AssertionError):
            verify_csv(self.output([]), self.response, [self.original])

    def test_extra_row_rejected(self):
        with self.assertRaises(AssertionError):
            verify_csv(self.output([self.row, self.row]), self.response, [self.original])


if __name__ == '__main__':
    unittest.main()
