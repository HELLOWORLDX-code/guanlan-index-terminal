from contextlib import ExitStack
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import sqlite3
import tempfile
import unittest

from tools import audit_retry_cohort as audit
from tools.retry_market_binding import apply_bound_status


FIRST = '0ca6f3dc-58f1-4a3f-9b1f-64e5b70cbbd7'
RETRY = ['58037772-492c-4d37-8a06-1bf94db3d803']


class RetryCohortAuditTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.directory = Path(self.temp.name)
        self.database = self.directory / 'fixture.db'
        self.first_codes = list(audit.FIRST_FIVE)
        self.codes = self.first_codes[:4] + [f'{i:06}.CSI' for i in range(100, 116)]
        self.first_rows = [dict(canonical_code=code, receipt_digest='a'*64) for code in self.first_codes]
        self.retry_rows = [dict(canonical_code=code, receipt_digest='b'*64, batch_id=RETRY[0])
                           for code in self.codes[4:]]
        self.chain = dict(status='pass', trade_date='20260831', receipt_rows=self.retry_rows)
        connection = sqlite3.connect(self.database)
        try:
            connection.execute('CREATE TABLE index_daily(canonical_code,batch_id,receipt_digest,trade_date,quality_status,variant,close,prev_close)')
            for code in self.codes:
                first = code in self.first_codes
                connection.execute('INSERT INTO index_daily VALUES (?,?,?,?,?,?,?,?)',
                    (code, FIRST if first else RETRY[0], ('a' if first else 'b')*64,
                     '20260831', 'accepted', 'PR', 4100., 4000.))
            connection.commit()
        finally:
            connection.close()
        for name in ('monitoring-status.envelope.json', 'monitoring-market.envelope.json'):
            (self.directory / name).write_bytes(b'fixture: verifiers mocked in orchestration test')
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.stack.enter_context(patch.object(audit, 'load_plan', return_value=({audit.COHORT: self.codes}, '')))
        self.stack.enter_context(patch.object(audit, 'verify_monitoring_300_scope', return_value=SimpleNamespace(license_status='tushare_entitled')))
        self.stack.enter_context(patch.object(audit, '_load_authorized_ui_ids', return_value=({code: code for code in self.codes}, '')))
        self.stack.enter_context(patch.object(audit, '_read_batch', return_value=({}, '')))
        self.partition = self.stack.enter_context(patch.object(audit, '_validate_partition', return_value=('', '20260831', self.first_rows)))
        self.validator = self.stack.enter_context(patch.object(audit, 'validate_chain', return_value=self.chain))
        self.status = self.stack.enter_context(patch.object(audit, 'verify_desktop_status_envelope'))
        self.market = self.stack.enter_context(patch.object(audit, 'verify_desktop_market_envelope'))

    def run_audit(self):
        return audit.audit_retry_cohort(FIRST, RETRY, database=self.database, directory=self.directory,
                                       now=datetime(2026, 8, 31, 11, tzinfo=timezone.utc))

    def test_full_scope_verified_and_values_not_returned(self):
        result = self.run_audit()
        self.assertEqual(result['status'], 'pass')
        self.assertEqual(result['receipt_count'], 20)
        self.assertEqual(result['batch_ids'], [FIRST] + RETRY)
        self.assertEqual(self.status.call_args.kwargs['required_ids'], frozenset(self.codes))
        self.assertEqual(set(self.market.call_args.args[2]), set(self.codes))
        self.assertEqual(len(result['evidence_digest']), 64)
        self.assertNotIn('4100', str(result))

    def test_chain_failure_and_date_mismatch_block(self):
        for chain, expected in [(dict(status='fail', error_code='retry_chain_incomplete'), 'retry_chain_incomplete'),
                                (dict(self.chain, trade_date='20260828'), 'cohort_partition_trade_date_mismatch')]:
            with self.subTest(expected=expected):
                self.validator.return_value = chain
                self.assertEqual(self.run_audit()['error_code'], expected)
        self.status.assert_not_called()

    def test_missing_receipt_bound_price_blocks(self):
        connection = sqlite3.connect(self.database)
        try:
            connection.execute('DELETE FROM index_daily WHERE canonical_code=?', (self.codes[0],))
            connection.commit()
        finally:
            connection.close()
        self.assertEqual(self.run_audit()['error_code'], 'desktop_market_database_identity_invalid')
        self.status.assert_not_called()

    def test_desktop_failure_never_reports_success(self):
        self.status.side_effect = ValueError('desktop_status_contract_invalid')
        result = self.run_audit()
        self.assertEqual(result['status'], 'fail')
        self.assertEqual(result['receipt_count'], 0)
        self.market.assert_not_called()

    def test_changed_projection_blocks(self):
        self.market.side_effect = lambda *args, **kwargs: (self.directory / 'monitoring-market.envelope.json').write_bytes(b'changed')
        self.assertEqual(self.run_audit()['error_code'], 'desktop_projection_changed_during_audit')


class BoundStatusTests(unittest.TestCase):
    def test_only_matching_waiting_fallback_is_corrected(self):
        base = dict(canonicalId='000001SH', monitoringState='waiting', reasonCode='monitoring_not_enabled',
                    targetTradeDate='20260831', lastValidTradeDate='20260831', retryCount=0)
        points = [dict(canonicalId='000001SH', dataDate='20260831')]
        self.assertEqual(apply_bound_status([base], points)[0]['monitoringState'], 'updated')
        self.assertEqual(base['monitoringState'], 'waiting')
        for changed in [dict(base, monitoringState='exception'), dict(base, monitoringState='delayed'),
                        dict(base, targetTradeDate='20260901'), dict(base, lastValidTradeDate='20260828'),
                        dict(base, reasonCode='local_status_unavailable'), dict(base, canonicalId='other')]:
            self.assertEqual(apply_bound_status([changed], points), [changed])


if __name__ == '__main__':
    unittest.main()
