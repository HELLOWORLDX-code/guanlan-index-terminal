"""Mutation tests for the independent real-data audit; no market DB writes."""
from pathlib import Path
import sys
import unittest


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.verify_recent_daily_continuity import verify_percentiles


class PercentileVerifierTests(unittest.TestCase):
    def fixture(self):
        # Repeated values verify upper-rank tie handling independently.
        raw = [{'trade_date': str(i), 'pb': i // 3 + 1} for i in range(60)]
        items = [{'tradeDate': str(i), 'percentile': (i // 3 + 1) * 5,
                  'percentiles': {'pb': (i // 3 + 1) * 5}} for i in range(60)]
        return items, raw

    def test_valid_ties(self):
        items, raw = self.fixture()
        self.assertEqual(verify_percentiles(items, raw, 'pb'), 120)

    def test_wrong_rank(self):
        for bad in (None, False, 0, -1, 101, float('nan'), float('inf'), 5.1):
            with self.subTest(bad=bad):
                items, raw = self.fixture()
                items[0]['percentile'] = bad
                with self.assertRaisesRegex(AssertionError, 'formula'):
                    verify_percentiles(items, raw, 'pb')

    def test_overlay_mismatch(self):
        items, raw = self.fixture()
        items[0]['percentiles']['pb'] = 50
        with self.assertRaisesRegex(AssertionError, 'formula'):
            verify_percentiles(items, raw, 'pb')

    def test_date_mismatch(self):
        items, raw = self.fixture()
        items[0]['tradeDate'] = 'other'
        with self.assertRaisesRegex(AssertionError, 'date_parity'):
            verify_percentiles(items, raw, 'pb')

    def test_invalid_sample(self):
        for bad in (None, 0, -1, True, float('nan'), float('inf')):
            with self.subTest(bad=bad):
                items, raw = self.fixture()
                raw[0]['pb'] = bad
                with self.assertRaisesRegex(AssertionError, 'sample_invalid'):
                    verify_percentiles(items, raw, 'pb')

    def test_short_sample(self):
        items, raw = self.fixture()
        with self.assertRaisesRegex(AssertionError, 'sample_invalid'):
            verify_percentiles(items[:59], raw[:59], 'pb')

    def test_missing_history_preserved(self):
        items, raw = self.fixture()
        raw.insert(0, {'trade_date': 'early', 'pb': None})
        items.insert(0, {'tradeDate': 'early', 'percentile': None, 'percentiles': {'pb': None}})
        self.assertEqual(verify_percentiles(items, raw, 'pb', allow_missing=True), 122)
        items[0]['percentile'] = 0
        with self.assertRaisesRegex(AssertionError, 'missing_metric_ranked'):
            verify_percentiles(items, raw, 'pb', allow_missing=True)

    def test_visible_window_uses_separate_full_history_reference(self):
        reference = [{'trade_date': str(i), 'pb': i + 1} for i in range(100)]
        raw = reference[40:]
        items = [{'tradeDate': row['trade_date'], 'percentile': row['pb'],
                  'percentiles': {'pb': row['pb']}} for row in raw]
        self.assertEqual(verify_percentiles(items, raw, 'pb', reference_raw=reference), 120)
        with self.assertRaisesRegex(AssertionError, 'formula'):
            verify_percentiles(items, raw, 'pb')

    def test_nulls_before_metric_coverage_stay_out_of_reference_sample(self):
        reference = [{'trade_date': 'early', 'pb': None}] + [
            {'trade_date': str(i), 'pb': i + 1} for i in range(100)]
        raw = reference[41:]
        items = [{'tradeDate': row['trade_date'], 'percentile': row['pb'],
                  'percentiles': {'pb': row['pb']}} for row in raw]
        self.assertEqual(verify_percentiles(items, raw, 'pb', allow_missing=True,
                                           reference_raw=reference), 120)
