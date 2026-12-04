"""Offline storage-boundary tests; synthetic fixtures never reach production."""
import copy
import sqlite3
import unittest

from probe_csi300_weights import URL
from weights_version_store import record_check


class WeightVersions(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.v = {'indexCode': '000300.CSI', 'asOf': '2026-07-31',
                  'source': URL, 'sha256': 'a' * 64,
                  'members': [{'code': f'{i:06d}', 'name': f'Fixture {i}',
                               'exchange': '上海证券交易所', 'weightPercent': 100 / 300}
                              for i in range(300)]}

    def save(self, value=None):
        return record_check(self.db, value or self.v, checked_at='2026-08-31T18:10:00+08:00')

    def test_idempotent_check(self):
        self.assertEqual('updated', self.save()['status'])
        self.assertEqual('unchanged', self.save()['status'])
        self.assertEqual(1, self.db.execute('SELECT count(*) FROM index_weight_versions').fetchone()[0])
        self.assertEqual(2, self.db.execute('SELECT count(*) FROM index_weight_checks').fetchone()[0])

    def test_newer_and_backdate(self):
        self.save()
        newer = dict(self.v, asOf='2026-08-31', sha256='b'*64)
        self.assertEqual('updated', self.save(newer)['status'])
        result = self.save()
        self.assertEqual('review_backdated', result['status'])
        self.assertEqual('2026-08-31', result['acceptedDate'])

    def test_same_date_revision_never_overwrites(self):
        self.save()
        self.assertEqual('review_same_date_revision', self.save(dict(self.v, sha256='c'*64))['status'])
        self.assertEqual('a'*64, self.db.execute('SELECT source_sha256 FROM index_weight_versions').fetchone()[0])

    def test_invalid_inputs_do_not_write(self):
        mutations = [lambda v: v.update(source='https://untrusted.invalid'),
                     lambda v: v.update(asOf='2026-09-01'),
                     lambda v: v['members'].pop(),
                     lambda v: v['members'][0].update(weightPercent=float('nan')),
                     lambda v: v['members'][0].update(weightPercent=True),
                     lambda v: v['members'][0].update(code='000001')]
        for mutate in mutations:
            v = copy.deepcopy(self.v)
            mutate(v)
            with self.subTest(value=v['asOf']), self.assertRaises(ValueError):
                self.save(v)
        self.assertEqual([], self.db.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall())

    def test_transaction_ownership(self):
        self.db.execute('BEGIN')
        with self.assertRaisesRegex(ValueError, 'already_active'):
            self.save()
        self.assertTrue(self.db.in_transaction)

    def test_other_data_untouched(self):
        self.db.execute('CREATE TABLE index_daily (close REAL)')
        self.db.execute('INSERT INTO index_daily VALUES (4609.18)')
        self.db.commit()
        self.save()
        self.assertEqual([(4609.18,)], self.db.execute('SELECT * FROM index_daily').fetchall())


if __name__ == '__main__':
    unittest.main()
