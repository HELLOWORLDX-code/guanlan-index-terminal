from datetime import date
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from daily_valuation.metric_history_backfill import _history_admitted, fetch, validate


class SSE50AdmissionTests(unittest.TestCase):
    def check_admission(self, entitled=True, endpoint=True, provider='000016.SH', variant='PR'):
        def permit(code, now, routes):
            return SimpleNamespace(provider_code='000300.SH') if code == '000300.CSI' and endpoint else None
        with patch('basic_metrics_monitor._load_admission',return_value=({},'')), \
             patch('basic_metrics_monitor._issue_permit',side_effect=permit), \
             patch('monitoring_scope_evidence.verify_monitoring_300_scope',return_value=SimpleNamespace(
                 license_status='tushare_entitled' if entitled else 'unverified',evidence_id='fixture')), \
             patch('monitoring_scope_evidence.monitoring_route',return_value=({'canonical_code':'000016.SH','provider_code':provider,'variant':variant},'')):
            return _history_admitted('000016.SH')

    def test_both_entitlement_and_identity_required(self):
        self.assertTrue(self.check_admission())
        self.assertFalse(self.check_admission(entitled=False))
        self.assertFalse(self.check_admission(endpoint=False))
        self.assertFalse(self.check_admission(provider='000300.SH'))
        self.assertFalse(self.check_admission(variant='TR'))

    def test_missing_user_authorization_stops_before_credentials(self):
        with patch('basic_metrics_monitor.load_tushare_token',side_effect=AssertionError('credential access')):
            with self.assertRaisesRegex(ValueError,'history_authorization'):
                fetch('000016.SH',date(2026,1,1),date(2026,8,28))

    def test_failed_admission_stops_before_credentials(self):
        with patch('daily_valuation.metric_history_backfill._history_admitted',return_value=False), \
             patch('basic_metrics_monitor.load_tushare_token',side_effect=AssertionError('credential access')):
            with self.assertRaisesRegex(ValueError,'history_admission'):
                fetch('000016.SH',date(2026,1,1),date(2026,8,28),True)

    def test_response_cannot_alias_another_index(self):
        row={'ts_code':'000300.SH','trade_date':'20260828','pe':10,'pe_ttm':11,'pb':1}
        with self.assertRaisesRegex(ValueError,'history_response_identity'):
            validate([row],'000016.SH',date(2026,1,1),date(2026,8,28))
