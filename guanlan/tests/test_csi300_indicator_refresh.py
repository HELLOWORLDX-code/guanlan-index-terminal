import copy
import unittest
from datetime import date
from tools.probe_csi300_indicator import HEADERS, SOURCE_FIELDS, validate, compare_observations


def observation(day, values=(12, 14, 2, 3)):
    return {'indexCode': '000300.CSI', 'tradeDate': day,
            'sourceValues': dict(zip(SOURCE_FIELDS, values))}


class IndicatorRefreshTests(unittest.TestCase):
    def test_rolling_window_keeps_old_dates_distinct_from_new(self):
        old = [observation('2026-08-27'), observation('2026-08-28')]
        new = [observation('2026-08-28'), observation('2026-08-31')]
        result = compare_observations(old, new)
        self.assertEqual(result['newDates'], ['2026-08-31'])
        self.assertEqual(result['datesOutsideNewWindow'], ['2026-08-27'])
        self.assertEqual(result['unchangedOverlapDays'], 1)
        self.assertEqual(result['revisions'], [])
        self.assertFalse(result['latestDateRegressed'])
        self.assertEqual(result['databaseWrites'], 0)

    def test_revision_reports_only_changed_source_field(self):
        old = [observation('2026-08-28')]
        new = [observation('2026-08-28', (12, 14, 2, 3.1))]
        saved = copy.deepcopy((old, new))
        result = compare_observations(old, new)
        self.assertEqual(result['revisions'], [{'tradeDate': '2026-08-28', 'fields': ['dp_index_shares']}])
        self.assertEqual((old, new), saved)
        self.assertNotIn('3.1', str(result))

    def test_identical_refresh_is_idempotent(self):
        rows = [observation('2026-08-28')]
        result = compare_observations(rows, rows)
        self.assertEqual(result['newDates'], [])
        self.assertEqual(result['revisions'], [])
        self.assertEqual(result['unchangedOverlapDays'], 1)

    def test_older_file_is_detected(self):
        result = compare_observations([observation('2026-08-31')], [observation('2026-08-28')])
        self.assertTrue(result['latestDateRegressed'])

    def test_duplicate_identity_and_alias_are_rejected(self):
        row = observation('2026-08-28')
        for rows in ([row, row], [dict(row, indexCode='000905.CSI')],
                     [dict(row, sourceValues={'dividend_yield': 3})]):
            with self.subTest(rows=rows), self.assertRaises(ValueError):
                compare_observations([], rows)

    def test_no_missing_calendar_days_filled(self):
        result = compare_observations([], [observation('2026-08-28'), observation('2026-08-31')])
        self.assertEqual(result['newDates'], ['2026-08-28', '2026-08-31'])

    def test_validation_does_not_grant_ttm_or_release(self):
        row = ['20260828', '000300', '沪深300指数', '沪深300', 'CSI 300 Index', 'CSI 300', 12, 14, 2, 3]
        result = validate(HEADERS, [row], date(2026, 8, 31))
        self.assertEqual(result['status'], 'candidate_only')
        self.assertFalse(result['valuationEnabled'])
        self.assertIn('dividend_window_definition', result['missingRequirements'])
        for bad in (float('nan'), float('inf'), -1, True, None):
            changed = row.copy()
            changed[-1] = bad
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                validate(HEADERS, [changed], date(2026, 8, 31))


if __name__ == '__main__':
    unittest.main()
