"""Offline provenance tests; no worker constructor/database/provider activity."""
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.tracked_monitoring_worker import TrackedMonitoringWorker, DailyUpdateWorker


class TrackedWorkerTests(unittest.TestCase):
    def setUp(self):
        self.worker = object.__new__(TrackedMonitoringWorker)

    def test_records_exact_order_and_keeps_final_counts(self):
        def cycle(worker, *args, **kwargs):
            worker.run_once('20260831', ['A', 'B'])
            return worker.run_once('20260831', ['B'])
        outcomes = [{'status': 'delayed', 'batch_id': 'first', 'success_count': 1, 'fail_count': 1},
                    {'status': 'success', 'batch_id': 'second', 'success_count': 1, 'fail_count': 0}]
        with patch.object(DailyUpdateWorker, 'run_once', side_effect=outcomes), \
                patch.object(DailyUpdateWorker, 'run_retry_cycle', new=cycle):
            result = self.worker.run_retry_cycle('20260831', codes=['A', 'B'])
        self.assertEqual(['first', 'second'], result['retry_batch_ids'])
        self.assertEqual(1, result['success_count'])
        self.assertEqual('second', result['batch_id'])
        self.assertIsNone(self.worker._execution_batches)

    def test_no_batch_for_early_restriction(self):
        with patch.object(DailyUpdateWorker, 'run_retry_cycle', return_value={'status': 'locked'}):
            self.assertEqual([], self.worker.run_retry_cycle()['retry_batch_ids'])

    def test_exception_clears_trace_and_next_execution_is_fresh(self):
        def broken(worker, *args, **kwargs):
            worker.run_once()
            raise ValueError('fixture')
        with patch.object(DailyUpdateWorker, 'run_once', return_value={'batch_id': 'old'}), \
                patch.object(DailyUpdateWorker, 'run_retry_cycle', new=broken):
            with self.assertRaises(ValueError):
                self.worker.run_retry_cycle()
        self.assertIsNone(self.worker._execution_batches)
        with patch.object(DailyUpdateWorker, 'run_retry_cycle', return_value={'status': 'locked'}):
            self.assertEqual([], self.worker.run_retry_cycle()['retry_batch_ids'])

    def test_reentry_rejected_without_losing_outer_trace(self):
        self.worker._execution_batches = ['outer']
        with self.assertRaises(RuntimeError):
            self.worker.run_retry_cycle()
        self.assertEqual(['outer'], self.worker._execution_batches)

    def test_direct_run_once_does_not_leak_into_next_cycle(self):
        with patch.object(DailyUpdateWorker, 'run_once', return_value={'batch_id': 'direct'}):
            self.worker.run_once()
        with patch.object(DailyUpdateWorker, 'run_retry_cycle', return_value={'status': 'locked'}):
            self.assertEqual([], self.worker.run_retry_cycle()['retry_batch_ids'])


if __name__ == '__main__':
    unittest.main()
