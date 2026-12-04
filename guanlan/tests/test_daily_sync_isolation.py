"""Daily cohort projection must preserve healthy peers and fail visibly."""
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from daily_valuation.sync import refresh_after_sync


class DailySyncIsolationTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.path = Path(self.directory.name) / 'existing.db'
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('CREATE TABLE original(value TEXT)')
            db.execute("INSERT INTO original VALUES('retained')")

    def tearDown(self):
        self.directory.cleanup()

    def run_sync(self, codes, side_effect):
        with patch('daily_valuation.sync.rebuild', side_effect=side_effect) as rebuild, \
             patch('daily_valuation.sync.inspect', return_value={'ready': False}):
            result = refresh_after_sync(self.path, codes)
        return result, rebuild

    def test_failed_index_does_not_starve_next_or_claim_complete(self):
        result, calls = self.run_sync(['000300.CSI', '000905.CSI'],
            [ValueError('private source detail'), {'indexCode': '000905.CSI', 'rows': 20}])
        self.assertEqual(calls.call_count, 2)
        self.assertEqual(result['status'], 'partial')
        self.assertEqual(result['failedIndices'], ['000300.CSI'])
        self.assertEqual(result['indices'][1]['rows'], 20)
        self.assertNotIn('private source detail', str(result))
        self.assertFalse(result['formalValuationReady'])
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute('SELECT value FROM original').fetchall(), [('retained',)])

    def test_storage_failure_stops_batch(self):
        with patch('daily_valuation.sync.rebuild', side_effect=sqlite3.OperationalError('disk')) as rebuild:
            with self.assertRaises(sqlite3.OperationalError):
                refresh_after_sync(self.path, ['000300.CSI', '000905.CSI'])
            self.assertEqual(rebuild.call_count, 1)

    def test_duplicate_identity_is_not_rebuilt_twice(self):
        result, calls = self.run_sync(['000300.CSI', '000300.CSI'], [{'rows': 1}])
        self.assertEqual(calls.call_count, 1)
        self.assertEqual(result['status'], 'materialized')
        self.assertEqual(result['failedIndices'], [])

    def test_missing_database_is_not_created(self):
        missing = self.path.parent / 'wrong.db'
        with self.assertRaises(sqlite3.OperationalError):
            refresh_after_sync(missing, ['000300.CSI'])
        self.assertFalse(missing.exists())

    def test_readiness_failure_is_visible_and_next_index_continues(self):
        with patch('daily_valuation.sync.rebuild', return_value={'rows': 1}), \
             patch('daily_valuation.sync.inspect', side_effect=[ValueError('bad evidence'), {'ready': False}]):
            result = refresh_after_sync(self.path, ['000300.CSI', '000905.CSI'])
        self.assertEqual(result['status'], 'partial')
        self.assertEqual(result['failedIndices'], ['000300.CSI'])
        self.assertEqual(len(result['formalReadiness']), 1)


if __name__ == '__main__':
    unittest.main()
