from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from tools import finalize_retry_cohort as finish
from tools import retry_cohort_receipt as receipt
from tools import run_monitoring_rollout_cohort as rollout

FIRST = '0ca6f3dc-58f1-4a3f-9b1f-64e5b70cbbd7'
LAST = '60cfd41a-71e1-418c-be4c-bfadea4abd34'


def pass_body():
    return dict(schema=receipt.SCHEMA, cohort_id=receipt.COHORT, batch_ids=[FIRST, LAST],
                trade_date='20260831', status='pass', error_code='', exit_code=0,
                completed_at=datetime.now(timezone.utc).isoformat(), monitoring_only=True,
                formal_valuation='disabled', route_count=20, receipt_count=20,
                evidence_digest='a'*64, desktop_status_sha256=hashlib.sha256(b'status').hexdigest(),
                desktop_market_sha256=hashlib.sha256(b'market').hexdigest())


class FinalizationTests(unittest.TestCase):
    def test_publish_order_and_full_cohort_not_last_subset(self):
        events = []
        outcome = dict(status='success', success_count=3, fail_count=0, batch_id=LAST,
                       cohort_id=receipt.COHORT, retry_batch_ids=[LAST])
        def market(value):
            events.append('market'); value['desktop_market_snapshot'] = 'written'
        def status(value):
            events.append('status'); value['desktop_status_snapshot'] = 'written'
        def audit(*args):
            events.append('audit'); return pass_body()
        def write(*args, **kwargs):
            events.append('receipt'); return Path('test.json')
        with patch.object(finish, 'publish_desktop_monitoring_market', market), \
             patch.object(finish, 'publish_desktop_monitoring_status', status), \
             patch.object(finish, 'audit_retry_cohort', audit), \
             patch.object(finish, 'write_pass_receipt', write), \
             patch.object(finish, 'verify_admitted_desktop', side_effect=lambda day: events.append('readback')):
            result = finish.finalize_retry_cohort(outcome, FIRST, '20260831')
        self.assertEqual(events, ['market', 'status', 'audit', 'receipt', 'status', 'readback'])
        self.assertEqual(result['status'], 'success')
        self.assertEqual(result['success_count'], 3)  # last-batch statistic preserved
        self.assertEqual(result['cohort_audited_route_count'], 20)
        self.assertEqual(result['cohort_rollout_projection'], 'written')

    def test_post_admission_refresh_failure_preserves_published_receipt_fact(self):
        for failure in ('unavailable', 'no_status_update', 'exception', 'stale_readback'):
            outcome = dict(status='success', success_count=3, fail_count=0, batch_id=LAST,
                           cohort_id=receipt.COHORT, retry_batch_ids=[LAST])
            calls = []
            def status(value):
                calls.append('status')
                if len(calls) == 1:
                    value['desktop_status_snapshot'] = 'written'
                elif failure == 'exception':
                    raise OSError('test refresh failure')
                elif failure == 'unavailable':
                    value['desktop_status_snapshot'] = 'unavailable'
                elif failure == 'stale_readback':
                    value['desktop_status_snapshot'] = 'written'
            with self.subTest(failure=failure), \
                 patch.object(finish, 'publish_desktop_monitoring_market', side_effect=lambda o: o.update(desktop_market_snapshot='written')), \
                 patch.object(finish, 'publish_desktop_monitoring_status', side_effect=status), \
                 patch.object(finish, 'audit_retry_cohort', return_value=pass_body()), \
                 patch.object(finish, 'write_pass_receipt', return_value=Path('published.json')) as writer, \
                 patch.object(finish, 'verify_admitted_desktop', side_effect=ValueError('desktop_status_rollout_invalid')):
                result = finish.finalize_retry_cohort(outcome, FIRST, '20260831')
            writer.assert_called_once()
            self.assertEqual(result['status'], 'blocked')
            self.assertEqual(result['cohort_audit_status'], 'pass')
            self.assertEqual(result['cohort_audit_file'], 'published.json')
            self.assertEqual(result['error_code'], 'cohort_admitted_desktop_refresh_failed')
            self.assertEqual(result['cohort_rollout_projection'], 'unavailable')

    def test_each_failure_prevents_successful_finalization(self):
        for stage in ('market', 'status', 'audit', 'write', 'date', 'batch'):
            outcome = dict(status='success', success_count=3, fail_count=0,
                           batch_id=FIRST if stage == 'batch' else LAST,
                           cohort_id=receipt.COHORT, retry_batch_ids=[LAST])
            body = pass_body()
            if stage == 'audit':
                body.update(status='fail', error_code='receipt_mismatch')
            if stage == 'date':
                body['trade_date'] = '20260828'
            with self.subTest(stage=stage), \
                 patch.object(finish, 'publish_desktop_monitoring_market', side_effect=lambda o: o.update(desktop_market_snapshot='unavailable' if stage == 'market' else 'written')), \
                 patch.object(finish, 'publish_desktop_monitoring_status', side_effect=lambda o: o.update(desktop_status_snapshot='unavailable' if stage == 'status' else 'written')), \
                 patch.object(finish, 'audit_retry_cohort', return_value=body), \
                 patch.object(finish, 'write_pass_receipt', side_effect=OSError('write failed') if stage == 'write' else None) as writer:
                result = finish.finalize_retry_cohort(outcome, FIRST, '20260831')
                self.assertEqual(result['status'], 'blocked')
                self.assertNotEqual(result['cohort_audit_status'], 'pass')
                if stage != 'write':
                    writer.assert_not_called()


class ReceiptTests(unittest.TestCase):
    def test_authenticated_receipt_consumption_and_tamper_rejection(self):
        with tempfile.TemporaryDirectory() as root:
            snapshots = Path(root) / 'snapshots'; snapshots.mkdir()
            audits = Path(root) / 'audits'
            (snapshots / 'monitoring-status.envelope.json').write_bytes(b'status')
            (snapshots / 'monitoring-market.envelope.json').write_bytes(b'market')
            body = pass_body()
            with patch.object(receipt, '_load_desktop_status_key', return_value=b'test-key'):
                path = receipt.write_pass_receipt(body, audits, snapshot_directory=snapshots)
                self.assertEqual(receipt.read_pass_receipt(path, snapshot_directory=snapshots), body)
                self.assertEqual(receipt.write_pass_receipt(body, audits, snapshot_directory=snapshots), path)
                with patch.object(rollout, 'AUDIT_DIRECTORY', audits):
                    self.assertEqual(rollout.cohort_audit_pass(receipt.COHORT), (True, '20260831'))
                tampered = json.loads(path.read_bytes()); tampered['evidence_digest'] = 'b'*64
                path.write_text(json.dumps(tampered), encoding='utf-8')
                with self.assertRaisesRegex(ValueError, 'signature_invalid'):
                    receipt.read_pass_receipt(path, snapshot_directory=snapshots)
                with patch.object(rollout, 'AUDIT_DIRECTORY', audits):
                    self.assertFalse(rollout.cohort_audit_pass(receipt.COHORT)[0])

    def test_shape_count_scope_time_and_digest_are_strict(self):
        base = pass_body()
        for field, value in [('receipt_count', 3), ('route_count', True), ('exit_code', False),
                             ('cohort_id', 'cohort-02-next60'), ('batch_ids', [FIRST, FIRST]),
                             ('trade_date', '20260230'), ('completed_at', '2099-01-01T00:00:00Z'),
                             ('desktop_market_sha256', ''), ('status', 'fail')]:
            with self.subTest(field=field), self.assertRaises(ValueError):
                receipt.validate_pass(dict(base, **{field: value}))

    def test_changed_projection_is_not_signed(self):
        with tempfile.TemporaryDirectory() as root:
            directory = Path(root)
            (directory / 'monitoring-status.envelope.json').write_bytes(b'changed')
            with self.assertRaisesRegex(ValueError, 'projection_changed'):
                receipt.write_pass_receipt(pass_body(), directory, snapshot_directory=directory)


if __name__ == '__main__':
    unittest.main()
