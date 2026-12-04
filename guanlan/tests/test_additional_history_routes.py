"""Historical route expansion must not silently expand automatic daily work."""
from datetime import date
from types import SimpleNamespace
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from unittest.mock import patch
from daily_valuation import metric_history_backfill as metrics
from daily_valuation import price_history_snapshot as prices
from daily_valuation.source_refresh import refresh_day

NEW = ('000001.SH', '399001.SZ', '399005.SZ')

class AdditionalHistoryRoutesTests(unittest.TestCase):
    def test_exact_provider_bindings_and_no_foreign_alias(self):
        for code in NEW:
            self.assertEqual(metrics.ROUTES[code], code)
            self.assertEqual(prices.ROUTES[code], code)
            row=dict(ts_code=code, trade_date='20260828', pe=12., pe_ttm=13., pb=1.3)
            self.assertEqual(metrics.validate([row],code,date(2026,8,28),date(2026,8,28)),[row])
            with self.assertRaises(ValueError):
                metrics.validate([dict(row,ts_code='000300.SH')],code,date(2026,8,28),date(2026,8,28))

    def test_licence_and_variant_remain_required(self):
        for code in NEW:
            for variant, entitled, expected in [('PR',True,True),('TR',True,False),('PR',False,False)]:
                with patch('basic_metrics_monitor._load_admission',return_value=({},'')), \
                     patch('basic_metrics_monitor._issue_permit',side_effect=lambda c,*_: SimpleNamespace(provider_code='000300.SH') if c=='000300.CSI' else None), \
                     patch('monitoring_scope_evidence.verify_monitoring_300_scope',return_value=SimpleNamespace(license_status='tushare_entitled' if entitled else 'unverified',evidence_id='fixture')), \
                     patch('monitoring_scope_evidence.monitoring_route',return_value=({'canonical_code':code,'provider_code':code,'variant':variant},'')):
                    self.assertEqual(metrics._history_admitted(code),expected)

    def test_explicit_authorization_before_credentials(self):
        with patch('basic_metrics_monitor.load_tushare_token',side_effect=AssertionError('credential accessed')):
            for code in NEW:
                with self.assertRaises(ValueError):
                    metrics.fetch(code,date(2026,8,28),date(2026,8,28))

    def test_new_history_routes_do_not_join_automatic_refresh(self):
        with patch('daily_valuation.source_refresh.sqlite3.connect',side_effect=AssertionError('database accessed')), \
             patch.object(metrics,'fetch',side_effect=AssertionError('network accessed')):
            result=refresh_day('unused',NEW,'2026-08-28',authorized=True)
            self.assertEqual(result,{'status':'not_applicable','indices':[]})

if __name__ == '__main__': unittest.main()
