"""Explicit ChiNext history admission must preserve identity and licence gates."""
from datetime import date
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from daily_valuation.metric_history_backfill import _history_admitted, fetch, validate


class ChiNextAdmissionTests(unittest.TestCase):
    def admitted(self, provider='399006.SZ', variant='PR', entitled=True, endpoint=True):
        def permit(code, now, routes):
            return SimpleNamespace(provider_code='000300.SH') if code == '000300.CSI' and endpoint else None
        with patch('basic_metrics_monitor._load_admission', return_value=({}, '')), \
             patch('basic_metrics_monitor._issue_permit', side_effect=permit), \
             patch('monitoring_scope_evidence.verify_monitoring_300_scope', return_value=SimpleNamespace(
                 license_status='tushare_entitled' if entitled else 'unverified', evidence_id='fixture')), \
             patch('monitoring_scope_evidence.monitoring_route', return_value=({
                 'canonical_code':'399006.SZ', 'provider_code':provider, 'variant':variant}, '')):
            return _history_admitted('399006.SZ')

    def test_exact_identity_and_both_permissions(self):
        self.assertTrue(self.admitted())
        self.assertFalse(self.admitted(provider='399006.SH'))
        self.assertFalse(self.admitted(variant='TR'))
        self.assertFalse(self.admitted(entitled=False))
        self.assertFalse(self.admitted(endpoint=False))

    def test_unauthorized_request_never_loads_credentials(self):
        with patch('basic_metrics_monitor.load_tushare_token', side_effect=AssertionError('credential access')):
            with self.assertRaisesRegex(ValueError, 'history_authorization'):
                fetch('399006.SZ', date(2026,1,1), date(2026,8,28))

    def test_failed_admission_never_loads_credentials(self):
        with patch('daily_valuation.metric_history_backfill._history_admitted', return_value=False), \
             patch('basic_metrics_monitor.load_tushare_token', side_effect=AssertionError('credential access')):
            with self.assertRaisesRegex(ValueError, 'history_admission'):
                fetch('399006.SZ', date(2026,1,1), date(2026,8,28), True)

    def test_wrong_market_response_rejected(self):
        row={'ts_code':'399006.SH','trade_date':'20260828','pe':30,'pe_ttm':31,'pb':5}
        with self.assertRaisesRegex(ValueError, 'history_response_identity'):
            validate([row], '399006.SZ', date(2026,1,1), date(2026,8,28))
