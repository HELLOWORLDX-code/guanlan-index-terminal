import sqlite3
import unittest
from unittest.mock import patch

from tools import retry_market_projection as projection


class RetryMarketProjectionTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.db.execute('''CREATE TABLE index_daily(code,canonical_code,provider_code,
            variant,quality_status,trade_date,batch_id,receipt_digest,close,prev_close)''')
        self.db.execute("INSERT INTO index_daily VALUES (?,?,?,?,?,?,?,?,?,?)",
                        ('000300.CSI', '000300.CSI', '000300.SH', 'PR', 'accepted',
                         '20260831', 'first', 'a'*64, 4100.0, 4000.0))
        self.result = dict(status='pass', trade_date='20260831', receipt_rows=[dict(
            canonical_code='000300.CSI', batch_id='first', receipt_digest='a'*64)])

    def read(self):
        with patch.object(projection, 'validate_chain', return_value=self.result) as validator, \
             patch.object(projection, 'load_monitoring_routes', return_value=(
                 {'000300.CSI': {'provider_code': '000300.SH'}}, '')):
            result = projection.read_retry_market_entries(
                self.db, ['first', 'last'], ['000300.CSI'], 'expansion',
                {'000300.CSI': '000300'})
            validator.assert_called_once_with(
                self.db, ['first', 'last'], ['000300.CSI'], 'expansion')
            return result

    def test_exact_receipt_point_and_derived_change(self):
        self.assertEqual(self.read(), [dict(canonicalId='000300', dataDate='20260831',
                                          close=4100.0, previousClose=4000.0, percentChange=2.5)])

    def test_incomplete_chain_rejected(self):
        self.result = dict(status='fail', error_code='retry_chain_incomplete')
        with self.assertRaisesRegex(ValueError, 'retry_chain_incomplete'):
            self.read()

    def test_identity_date_batch_digest_and_quality_mutations_rejected(self):
        for field, value in [('provider_code', '000905.SH'), ('canonical_code', '000905.CSI'),
                             ('trade_date', '20260828'), ('batch_id', 'other'),
                             ('receipt_digest', 'b'*64), ('quality_status', 'pending'),
                             ('variant', 'TR'), ('close', 0), ('prev_close', None),
                             ('close', float('inf'))]:
            with self.subTest(field=field, value=value):
                self.db.execute('SAVEPOINT mutation')
                self.db.execute(f'UPDATE index_daily SET {field}=?', (value,))
                with self.assertRaises(ValueError):
                    self.read()
                self.db.execute('ROLLBACK TO mutation')
                self.db.execute('RELEASE mutation')

    def test_duplicate_exact_row_rejected(self):
        self.db.execute('INSERT INTO index_daily SELECT * FROM index_daily')
        with self.assertRaisesRegex(ValueError, 'row_identity_invalid'):
            self.read()

    def test_merge_preserves_newer_and_accepts_identical(self):
        current = self.read()
        older = [dict(current[0], dataDate='20260828')]
        self.assertEqual(projection.merge_retry_market_entries(current, older), current)
        self.assertEqual(projection.merge_retry_market_entries(older, current), current)
        self.assertEqual(projection.merge_retry_market_entries(current, current), current)
        self.assertEqual(projection.merge_retry_market_entries([], current), current)

    def test_merge_rejects_same_date_conflict_and_duplicate(self):
        current = self.read()
        with self.assertRaisesRegex(ValueError, 'same_date_conflict'):
            projection.merge_retry_market_entries(current, [dict(current[0], close=4200)])
        with self.assertRaisesRegex(ValueError, 'duplicate_identity'):
            projection.merge_retry_market_entries([], current + current)


if __name__ == '__main__':
    unittest.main()
