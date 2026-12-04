import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from tools import retry_market_binding as binding
from tools import run_authorized_after_close_monitoring as after_close
from tests import test_desktop_monitoring_market_snapshot as fixtures
import desktop_monitoring_market_snapshot as market


BOUND = {'cohort_id': binding.COHORT, 'batch_ids': ['58037772-492c-4d37-8a06-1bf94db3d803']}


class BindingTests(unittest.TestCase):
    def test_authenticated_roundtrip_and_tampering(self):
        with tempfile.TemporaryDirectory() as root:
            directory = Path(root)
            key = b'test-only-key'
            self.assertIsNone(binding.load_binding(directory, key))
            binding.save_binding(directory, key, BOUND)
            self.assertEqual(binding.load_binding(directory, key), BOUND)
            with self.assertRaisesRegex(ValueError, 'signature_invalid'):
                binding.load_binding(directory, b'wrong-key')
            path = directory / binding.FILE_NAME
            envelope = json.loads(path.read_bytes())
            envelope['binding']['batch_ids'] = ['2f6f656d-efb6-494b-9556-b0efb65486e9']
            path.write_text(json.dumps(envelope), encoding='utf-8')
            with self.assertRaisesRegex(ValueError, 'signature_invalid'):
                binding.load_binding(directory, key)

    def test_rejects_invalid_shape_and_other_cohorts(self):
        for value in [None, {}, dict(BOUND, extra=True), dict(BOUND, cohort_id='cohort-02-next60'),
                      dict(BOUND, batch_ids=[]), dict(BOUND, batch_ids=['bad']),
                      dict(BOUND, batch_ids=BOUND['batch_ids'] * 2)]:
            with self.subTest(value=value), self.assertRaises(ValueError):
                binding.validate_binding(value)

    def test_plan_scope_is_derived_not_caller_selected(self):
        codes = [f'{i:06}.CSI' for i in range(100, 116)]
        plan = {binding.COHORT: codes + list(binding.FIRST_FIVE)[:4]}
        connection, ids = object(), object()
        with patch.object(binding, 'load_plan', return_value=(plan, '')), \
             patch.object(binding, 'read_retry_market_entries', return_value=[]) as reader:
            binding.read_bound_entries(connection, BOUND, ids)
            reader.assert_called_once_with(connection, BOUND['batch_ids'], codes,
                                            'monitoring-cohort-01-mvp20-expansion', ids)
        with patch.object(binding, 'load_plan', return_value=(None, 'plan_invalid')):
            with self.assertRaisesRegex(ValueError, 'plan_invalid'):
                binding.read_bound_entries(connection, BOUND, ids)

    def test_wrapper_forwards_execution_trace_without_promoting_outcome(self):
        writer = Mock()
        outcome = dict(status='blocked', cohort_audit_status='not_attempted',
                       error_code='cohort_batch_incomplete_for_audit',
                       cohort_id=BOUND['cohort_id'], retry_batch_ids=BOUND['batch_ids'])
        after_close.publish_desktop_monitoring_market(outcome, writer=writer)
        writer.assert_called_once_with(retry_cohort_id=BOUND['cohort_id'],
                                       retry_batch_ids=BOUND['batch_ids'])
        self.assertEqual(outcome['status'], 'blocked')
        self.assertEqual(outcome['cohort_audit_status'], 'not_attempted')


class PublicationReplayTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.MonitoringMarketSnapshotTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.tearDown)
        self.point = dict(canonicalId='000300', dataDate='20260831', close=4200.0,
                          previousClose=4100.0, percentChange=2.439024)

    def publish(self, **kwargs):
        return market.write_local_monitoring_market_snapshot(
            self.fixture.database, self.fixture.directory, **kwargs)

    def test_first_publication_and_untraced_refresh_revalidate_and_match(self):
        with patch.object(binding, 'read_bound_entries', return_value=[self.point]) as reader:
            first = self.publish(retry_cohort_id=BOUND['cohort_id'], retry_batch_ids=BOUND['batch_ids'])
            self.assertEqual(self.fixture._read_payload(first)['entries'], [self.point])
            second = self.publish()
            self.assertEqual(self.fixture._read_payload(second)['entries'], [self.point])
            self.assertEqual(reader.call_count, 2)
            self.assertEqual(reader.call_args.args[1], BOUND)

    def test_failed_revalidation_keeps_existing_market_bytes(self):
        with patch.object(binding, 'read_bound_entries', return_value=[self.point]):
            path = self.publish(retry_cohort_id=BOUND['cohort_id'], retry_batch_ids=BOUND['batch_ids'])
        original = path.read_bytes()
        with patch.object(binding, 'read_bound_entries', side_effect=ValueError('receipt_changed')):
            with self.assertRaisesRegex(ValueError, 'receipt_changed'):
                self.publish()
        self.assertEqual(path.read_bytes(), original)

    def test_binding_survives_market_write_failure_for_next_refresh(self):
        with patch.object(binding, 'read_bound_entries', return_value=[self.point]), \
             patch.object(market, '_write_atomic', side_effect=OSError('publication_failed')):
            with self.assertRaises(OSError):
                self.publish(retry_cohort_id=BOUND['cohort_id'], retry_batch_ids=BOUND['batch_ids'])
        self.assertTrue((self.fixture.directory / binding.FILE_NAME).is_file())
        with patch.object(binding, 'read_bound_entries', return_value=[self.point]):
            self.assertEqual(self.fixture._read_payload(self.publish())['entries'], [self.point])

    def test_older_binding_cannot_replace_newer_binding(self):
        with patch.object(binding, 'read_bound_entries', return_value=[self.point]):
            self.publish(retry_cohort_id=BOUND['cohort_id'], retry_batch_ids=BOUND['batch_ids'])
        path = self.fixture.directory / binding.FILE_NAME
        original = path.read_bytes()
        with patch.object(binding, 'read_bound_entries', side_effect=[
                [self.point], [dict(self.point, dataDate='20260828')]]):
            with self.assertRaisesRegex(ValueError, 'date_regression'):
                self.publish(retry_cohort_id=BOUND['cohort_id'], retry_batch_ids=BOUND['batch_ids'])
        self.assertEqual(path.read_bytes(), original)


if __name__ == '__main__':
    unittest.main()
