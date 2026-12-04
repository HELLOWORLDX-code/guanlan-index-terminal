import copy
from datetime import date
import hashlib
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from tools import csi300_indicator_history as history
from tools.probe_csi300_indicator import SOURCE_FIELDS


def row(day, dp=3):
    return {'tradeDate': day, 'sourceValues': dict(zip(SOURCE_FIELDS, (12, 14, 2, dp)))}


class IndicatorHistoryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.parsed = {}

    def archive(self, name, rows):
        raw = name.encode()
        digest = hashlib.sha256(raw).hexdigest()
        folder = self.root / digest
        folder.mkdir(exist_ok=True)
        (folder / '000300indicator.xls').write_bytes(raw)
        self.parsed[raw] = {'firstDate': rows[0]['tradeDate'], 'lastDate': rows[-1]['tradeDate'],
                            'recordCount': len(rows), 'observations': rows}
        return digest

    def collect(self):
        with patch.object(history, 'parse_observations', side_effect=lambda raw, today: self.parsed[raw]):
            return history.collect_history(self.root, date(2026, 8, 31))

    def test_rolling_window_retains_old_dates_without_weekends(self):
        a = self.archive('old', [row('2026-08-27'), row('2026-08-28')])
        b = self.archive('new', [row('2026-08-28'), row('2026-08-31')])
        result = self.collect()
        self.assertEqual([r['tradeDate'] for r in result['items']],
                         ['2026-08-27', '2026-08-28', '2026-08-31'])
        self.assertEqual(result['items'][1]['variants']['dp_index_shares'],
                         [{'value': 3, 'artifactSha256s': sorted([a, b])}])
        self.assertEqual(result['recordCount'], 3)
        self.assertEqual(result['conflictDays'], 0)

    def test_conflict_preserves_both_versions_and_unaffected_fields(self):
        self.archive('old', [row('2026-08-28')])
        self.archive('new', [row('2026-08-28', 3.1)])
        result = self.collect()
        item = result['items'][0]
        self.assertEqual(item['conflictingFields'], ['dp_index_shares'])
        self.assertIsNone(item['sourceValues']['dp_index_shares'])
        self.assertEqual(item['sourceValues']['pe_index_shares'], 14)
        self.assertEqual([v['value'] for v in item['variants']['dp_index_shares']], [3, 3.1])
        self.assertEqual(result['conflictDays'], 1)
        self.assertEqual(item['status'], 'source_revision_conflict')

    def test_repeated_read_is_identical_and_does_not_change_archive(self):
        self.archive('one', [row('2026-08-28')])
        before = {p: p.read_bytes() for p in self.root.glob('*/*')}
        inputs = copy.deepcopy(self.parsed)
        self.assertEqual(self.collect(), self.collect())
        self.assertEqual(before, {p: p.read_bytes() for p in self.root.glob('*/*')})
        self.assertEqual(inputs, self.parsed)

    def test_equal_observations_in_distinct_files_do_not_duplicate_dates(self):
        for name in ('a', 'b', 'c'):
            self.archive(name, [row('2026-08-28')])
        result = self.collect()
        self.assertEqual(result['artifactCount'], 3)
        self.assertEqual(result['recordCount'], 1)
        self.assertEqual(len(result['items'][0]['variants']['dp_index_shares'][0]['artifactSha256s']), 3)

    def test_zero_kept_raw_but_no_valuation_or_pit_granted(self):
        self.archive('zero', [row('2026-08-28', 0)])
        result = self.collect()
        self.assertEqual(result['items'][0]['sourceValues']['dp_index_shares'], 0)
        self.assertFalse(result['valuationEnabled'])
        self.assertFalse(result['pointInTimeEligible'])
        self.assertEqual(result['databaseWrites'], 0)
        self.assertNotIn('dividend_yield', result['items'][0]['sourceValues'])

    def test_hash_mismatch_rejected_before_parser(self):
        digest = self.archive('one', [row('2026-08-28')])
        (self.root / digest / '000300indicator.xls').write_bytes(b'changed')
        with patch.object(history, 'parse_observations') as parser:
            with self.assertRaisesRegex(ValueError, 'hash_mismatch'):
                history.collect_history(self.root, date(2026, 8, 31))
            parser.assert_not_called()

    def test_non_hash_archive_rejected(self):
        folder = self.root / 'latest'
        folder.mkdir()
        (folder / '000300indicator.xls').write_bytes(b'one')
        with self.assertRaisesRegex(ValueError, 'path_invalid'):
            self.collect()

    def test_empty_or_missing_archive_rejected(self):
        for folder in (self.root, self.root / 'missing'):
            with self.assertRaises(ValueError):
                history.collect_history(folder, date(2026, 8, 31))

    def test_oversized_file_rejected(self):
        digest = self.archive('one', [row('2026-08-28')])
        (self.root / digest / '000300indicator.xls').write_bytes(b'x' * 2_000_001)
        with self.assertRaisesRegex(ValueError, 'oversized'):
            self.collect()

    def test_real_parser_rejects_hash_valid_non_workbook(self):
        self.archive('not a workbook', [row('2026-08-28')])
        with self.assertRaisesRegex(ValueError, 'indicator_file_invalid'):
            history.collect_history(self.root, date(2026, 8, 31))


if __name__ == '__main__':
    unittest.main()
