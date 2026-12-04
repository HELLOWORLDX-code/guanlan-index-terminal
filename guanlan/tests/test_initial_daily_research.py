"""Offline bootstrap chart-refresh integration, without production I/O."""
import contextlib
import io
from datetime import datetime, timezone
from pathlib import Path
import unittest
from unittest.mock import patch
from tools import run_first5_initial_monitoring as entry


class InitialDailyResearchTests(unittest.TestCase):
    def outcome(self):
        return {'status': 'success', 'success_count': 5, 'fail_count': 0,
                'basic_metrics_monitoring': 'success',
                'basic_metrics_completed_codes': ['000300.CSI']}

    def test_success_refreshes_source_before_daily_projection(self):
        order = []
        codes = ['000300.CSI', '000905.CSI', '000922.CSI', 'H30269.CSI', '399971.SZ']
        db = Path('fixture-only.db')
        def source(outcome, actual_codes, actual_db, day):
            self.assertEqual((actual_codes, actual_db, day), (codes, db, '2026-08-31'))
            order.append('source')
            return {**outcome, 'daily_source_refresh': {'status': 'complete'}}
        def project(actual_db, actual_codes):
            self.assertEqual((actual_db, actual_codes), (db, codes))
            order.append('projection')
            return {'status': 'materialized'}
        with patch.object(entry, 'refresh_completed_metric_sources', side_effect=source), \
             patch('daily_valuation.sync.refresh_after_sync', side_effect=project):
            result = entry.refresh_initial_research(self.outcome(), codes, db,
                now=datetime(2026, 8, 31, 8, 10, tzinfo=timezone.utc))
        self.assertEqual(order, ['source', 'projection'])
        self.assertEqual(result['daily_research']['status'], 'materialized')

    def test_incomplete_price_never_reaches_source_or_database(self):
        for changes in ({'status': 'blocked'}, {'success_count': 4}, {'fail_count': 1}):
            outcome = {**self.outcome(), **changes}
            with patch.object(entry, 'refresh_completed_metric_sources', side_effect=AssertionError('source forbidden')), \
                 patch('daily_valuation.sync.refresh_after_sync', side_effect=AssertionError('database forbidden')):
                self.assertEqual(entry.refresh_initial_research(outcome, [], Path('fixture-only.db')), outcome)

    def test_projection_error_preserves_price_success_but_records_failure(self):
        with patch.object(entry, 'refresh_completed_metric_sources', side_effect=lambda result, *args: dict(result)), \
             patch('daily_valuation.sync.refresh_after_sync', side_effect=OSError('fixture')):
            result = entry.refresh_initial_research(self.outcome(), ['000300.CSI'], Path('fixture-only.db'))
        self.assertEqual(result['status'], 'success')
        self.assertEqual(result['daily_research']['status'], 'failed')

    def test_cli_does_not_hide_incomplete_research(self):
        for extra in ({'daily_research': {'status': 'failed'}},
                      {'daily_source_refresh': {'status': 'partial'}},
                      {'daily_research': None},
                      {'basic_metrics_monitoring': 'partial'}):
            with patch.object(entry, 'execute', return_value={**self.outcome(), **extra}), \
                 contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(entry.main(['--execute', '--acknowledge-monitoring-only']), 1)


if __name__ == '__main__':
    unittest.main()
