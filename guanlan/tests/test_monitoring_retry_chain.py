import copy
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools import monitoring_retry_chain as chain


MODE = 'monitoring-test-expansion'
DAY = '20260831'


def batch(good, delayed):
    rows = {'batch': (DAY, 'delayed' if delayed else 'success',
                      MODE, len(good), len(delayed)), 'items': [], 'receipts': [], 'daily': [], 'valuation_count': 0}
    for code in good + delayed:
        ok = code in good
        rows['items'].append((code, DAY, 'updated' if ok else 'delayed', '' if ok else 'provider_empty_response', 'a' * 64))
        rows['receipts'].append((code, code, 'PR', 'accepted' if ok else 'blocked',
                                 'tushare_entitled' if ok else 'unverified', 'index_daily', DAY, DAY, 'a' * 64))
        if ok:
            rows['daily'].append((code, code, 'PR', DAY, 'accepted', 'a' * 64))
    return rows


class RetryChainTests(unittest.TestCase):
    def setUp(self):
        self.rows = {'b1': batch(['A'], ['B']), 'b2': batch([], ['B']), 'b3': batch(['B'], [])}
        self.times = {'b1': ('2026-08-31T17:25:00', '2026-08-31T17:25:01'),
                      'b2': ('2026-08-31T17:30:00', '2026-08-31T17:30:01'),
                      'b3': ('2026-08-31T17:40:00', '2026-08-31T17:40:01')}

    def run_chain(self, ids=None):
        connection = Mock()
        connection.execute.side_effect = lambda sql, args: Mock(fetchone=lambda: self.times[args[0]])
        route = lambda code: ({'provider_code': code}, '')
        with patch.object(chain, '_read_batch', side_effect=lambda c, b: (self.rows[b], '')), \
                patch.object(chain, 'monitoring_route', side_effect=route), \
                patch('tools.audit_monitoring_rollout_cohort.monitoring_route', side_effect=route):
            return chain.validate_chain(connection, ids or ['b1', 'b2', 'b3'], ['A', 'B'], MODE)

    def test_complete_chain_preserves_each_receipt_batch(self):
        result = self.run_chain()
        self.assertEqual('pass', result['status'])
        self.assertEqual([('A', 'b1'), ('B', 'b3')], [(r['canonical_code'], r['batch_id']) for r in result['receipt_rows']])

    def test_incomplete_chain_rejected(self):
        self.assertEqual('retry_chain_incomplete', self.run_chain(['b1', 'b2'])['error_code'])

    def test_incomplete_chain_exposes_only_the_real_pending_set_for_recovery(self):
        connection = Mock()
        connection.execute.side_effect = lambda sql, args: Mock(fetchone=lambda: self.times[args[0]])
        route = lambda code: ({'provider_code': code}, '')
        with patch.object(chain, '_read_batch', side_effect=lambda c, b: (self.rows[b], '')), \
                patch.object(chain, 'monitoring_route', side_effect=route), \
                patch('tools.audit_monitoring_rollout_cohort.monitoring_route', side_effect=route):
            result = chain.inspect_chain(
                connection, ['b1', 'b2'], ['A', 'B'], MODE, require_complete=False
            )
        self.assertEqual('incomplete', result['status'])
        self.assertEqual(['B'], result['pending_codes'])
        self.assertEqual([('A', 'b1')], [
            (row['canonical_code'], row['batch_id']) for row in result['receipt_rows']
        ])

    def test_reviewed_delayed_provider_migration_preserves_old_pending_receipt(self):
        code = '000821.SH'
        self.rows = {'b1': batch([], [code])}
        self.times = {'b1': ('2026-09-01T17:25:00', '2026-09-01T17:25:01')}
        self.rows['b1']['batch'] = ('20260901', 'delayed', MODE, 0, 1)
        self.rows['b1']['items'][0] = (code, '20260901', 'delayed', 'provider_empty_response', 'a' * 64)
        self.rows['b1']['receipts'][0] = (
            code, code, 'PR', 'blocked', 'unverified', 'index_daily', '20260901', '20260901', 'a' * 64
        )
        connection = Mock()
        connection.execute.side_effect = lambda sql, args: Mock(fetchone=lambda: self.times[args[0]])
        route = lambda value: ({'provider_code': '000821.CSI' if value == code else value}, '')
        with patch.object(chain, '_read_batch', side_effect=lambda c, b: (self.rows[b], '')), \
                patch.object(chain, 'monitoring_route', side_effect=route), \
                patch('tools.audit_monitoring_rollout_cohort.monitoring_route', side_effect=route):
            result = chain.inspect_chain(connection, ['b1'], [code], MODE, require_complete=False)
        self.assertEqual('incomplete', result['status'])
        self.assertEqual([code], result['pending_codes'])

    def test_delayed_provider_migration_is_exact_and_time_bounded(self):
        self.assertTrue(chain._delayed_provider_matches('000821.SH', '000821.SH', '000821.CSI', '20260901'))
        self.assertFalse(chain._delayed_provider_matches('000821.SH', '000821.SH', '000821.CSI', '20260902'))
        self.assertFalse(chain._delayed_provider_matches('000821.SH', 'other', '000821.CSI', '20260901'))
        self.assertFalse(chain._delayed_provider_matches('other', '000821.SH', '000821.CSI', '20260901'))

    def test_equivalent_utc_and_local_timestamps_pass(self):
        self.times['b2'] = ('2026-08-31T09:30:00Z', '2026-08-31T09:30:01+00:00')
        self.times['b3'] = ('2026-08-31T17:40:00+08:00', '2026-08-31T09:40:01Z')
        self.assertEqual('pass', self.run_chain()['status'])

    def test_offset_cannot_hide_reversed_batch_time(self):
        self.times['b2'] = ('2026-08-31T17:30:00Z', '2026-08-31T17:30:01+08:00')
        self.assertEqual('retry_chain_order_invalid', self.run_chain()['error_code'])

    def test_offset_cannot_hide_overlapping_retry(self):
        self.times['b1'] = ('2026-08-31T09:25:00Z', '2026-08-31T09:35:00Z')
        self.assertEqual('retry_chain_order_invalid', self.run_chain()['error_code'])

    def test_malformed_timestamps_fail_closed(self):
        for value in (None, '', '2026-08-31', '2026-02-30T17:30:00', 'not-a-time', 42):
            with self.subTest(value=value):
                self.times['b2'] = (value, '2026-08-31T17:30:01')
                self.assertEqual('retry_chain_order_invalid', self.run_chain()['error_code'])

    def test_touching_intervals_and_fractional_seconds(self):
        self.times['b2'] = ('2026-08-31T09:25:01.000Z', '2026-08-31T17:30:01.123456+08:00')
        self.assertEqual('pass', self.run_chain()['status'])

    def test_reordered_or_duplicate_batches_rejected(self):
        for ids in (['b1', 'b1'], ['b2', 'b1', 'b3']):
            self.assertEqual('fail', self.run_chain(ids)['status'])

    def test_retry_chain_capacity_is_bounded_for_hourly_recovery(self):
        self.assertEqual(
            'retry_chain_shape_invalid',
            self.run_chain([f'b{number}' for number in range(65)])['error_code'],
        )

    def test_mutated_evidence_rejected(self):
        original = copy.deepcopy(self.rows)
        mutations = [
            lambda r: r['b2'].update(batch=('20260901', 'delayed', MODE, 0, 1)),
            lambda r: r['b2'].update(items=[('A', DAY, 'delayed', 'provider_empty_response', 'a'*64)]),
            lambda r: r['b2'].update(items=[('B', DAY, 'restricted', 'license_denied', 'a'*64)]),
            lambda r: r['b2'].update(receipts=[]),
            lambda r: r['b3'].update(daily=[]),
            lambda r: r['b3'].update(valuation_count=1),
            lambda r: r['b1'].update(batch=(DAY, 'partial', MODE, 2, 0)),
        ]
        for mutate in mutations:
            self.rows = copy.deepcopy(original)
            mutate(self.rows)
            self.assertEqual('fail', self.run_chain()['status'])


if __name__ == '__main__':
    unittest.main()
