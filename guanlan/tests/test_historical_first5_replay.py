"""Historical admission is independent of a mutable current-day UI envelope."""
from pathlib import Path
from contextlib import closing
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch, Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tools import cohort_projection as projection
from tools import run_monitoring_rollout_cohort as rollout
from tools import run_first5_initial_monitoring as initial

IDS = [f'00000000-0000-0000-0000-{number:012d}' for number in range(1, 5)]


class HistoricalReplayTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='guanlan-history-replay-')
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        (self.root / 'data').mkdir()
        self.db = self.root / 'data' / 'guanlan_mvp.db'
        with closing(sqlite3.connect(self.db)) as connection, connection:
            connection.execute('CREATE TABLE daily_update_batches(batch_id TEXT,target_trade_date TEXT,mode TEXT,started_at TEXT)')
            connection.execute('CREATE TABLE valuation_daily(value REAL)')
            for index in range(4):
                # Include an incomplete and a zero-success retry before the
                # recorded tail; a later attempt is outside that old receipt.
                connection.execute('INSERT INTO daily_update_batches VALUES(?,?,?,?)',
                    (IDS[index], '20260907', 'scheduled', f'2026-09-07T{16+index}:10:00'))

    def replay(self, **kwargs):
        return projection.inspect_scheduled_history(self.root, '20260907', batch_id=IDS[2], **kwargs)

    def test_replay_includes_all_attempts_through_tail_and_no_mutable_ui(self):
        rows = [{'canonical_code': 'A', 'receipt_digest': 'a'*64, 'batch_id': IDS[0]}]
        points = [{'canonicalId': 'A', 'close': 1, 'previousClose': 1, 'dataDate': '20260907'}]
        before = self.db.read_bytes()
        with patch.object(projection, '_load_authorized_ui_ids', return_value=({'A':'A'}, '')), \
             patch.object(projection, 'scheduled_codes', return_value=['A']) as codes, \
             patch.object(projection, 'verify_run_ledger') as ledger, \
             patch('tools.monitoring_retry_chain.validate_chain', return_value={'status':'pass', 'trade_date':'20260907', 'receipt_rows':rows}) as chain, \
             patch.object(projection, 'read_binding_points', return_value=points), \
             patch.object(projection, 'verify_desktop_status_envelope', side_effect=AssertionError('current UI forbidden')), \
             patch.object(projection, 'verify_desktop_market_envelope', side_effect=AssertionError('current UI forbidden')):
            value = self.replay()
        self.assertEqual(rows, value['receipt_rows'])
        self.assertEqual(projection.values_digest(points), value['value_digest'])
        self.assertEqual(IDS[:3], codes.call_args.args[1])
        self.assertEqual(IDS[:3], ledger.call_args.args[1])
        self.assertEqual(IDS[:3], chain.call_args.args[1])
        self.assertEqual(before, self.db.read_bytes())

    def test_replay_rejects_partial_scope_or_foreign_date(self):
        for result in ({'status':'incomplete','trade_date':'20260907'},
                       {'status':'pass','trade_date':'20260906'}):
            with patch.object(projection, '_load_authorized_ui_ids', return_value=({'A':'A'}, '')), \
                 patch.object(projection, 'scheduled_codes', return_value=['A']), \
                 patch.object(projection, 'verify_run_ledger'), \
                 patch('tools.monitoring_retry_chain.validate_chain', return_value=result), \
                 patch.object(projection, 'read_binding_points') as read:
                with self.assertRaisesRegex(ValueError, 'historical_scheduled_chain_incomplete'):
                    self.replay()
                read.assert_not_called()

    def test_replay_rejects_manual_tail_and_timestamp_ambiguity(self):
        with patch.object(projection, '_load_authorized_ui_ids', return_value=({'A':'A'}, '')):
            with closing(sqlite3.connect(self.db)) as connection, connection:
                connection.execute("UPDATE daily_update_batches SET mode='manual-backfill' WHERE batch_id=?", (IDS[2],))
            with self.assertRaisesRegex(ValueError, 'historical_scheduled_tail_invalid'):
                self.replay()
            with closing(sqlite3.connect(self.db)) as connection, connection:
                connection.execute("UPDATE daily_update_batches SET mode='scheduled' WHERE batch_id=?", (IDS[2],))
                connection.execute("UPDATE daily_update_batches SET started_at='2026-09-07T18:10:00' WHERE batch_id=?", (IDS[3],))
            with self.assertRaisesRegex(ValueError, 'historical_scheduled_tail_ambiguous'):
                self.replay()

    def test_original_receipt_digest_is_mandatory_and_exact(self):
        good = dict(status='pass', exit_code=0, monitoring_only=True, formal_valuation='disabled',
                    route_count=5, receipt_count=5, trade_date='20260907', evidence_digest='a'*64)
        with patch.object(rollout.audit_first5_monitoring_batch, 'audit', return_value=good) as audit:
            self.assertEqual((True,'20260907'), rollout.revalidate_first5_batch(IDS[2], expected_evidence_digest='a'*64))
            audit.assert_called_with(IDS[2], historical_replay=True)
            for digest in (None, 'b'*64, 'A'*64, '', True):
                self.assertFalse(rollout.revalidate_first5_batch(IDS[2], expected_evidence_digest=digest)[0])
            for changes in (dict(status='fail'), dict(receipt_count=4), dict(formal_valuation='enabled')):
                audit.return_value = dict(good, **changes)
                self.assertFalse(rollout.revalidate_first5_batch(IDS[2], expected_evidence_digest='a'*64)[0])

    def test_direct_initial_entry_cannot_bootstrap_invalid_old_admission(self):
        routes = {str(number):{'provider_code':str(number)} for number in range(5)}
        with patch.object(initial, 'verify_first5_tushare_license_bundle', return_value=Mock(license_status='tushare_entitled')), \
             patch.object(initial, '_routes', return_value=(routes,'')), \
             patch.object(initial.rollout, 'latest_first5_pass', return_value=(False, 'first5_e2e_audit_current_validation_failed')):
            result = initial.resolve()
        self.assertEqual('restricted', result['status'])
        self.assertEqual('first5_e2e_audit_current_validation_failed', result['error_code'])


if __name__ == '__main__':
    unittest.main()
