from pathlib import Path
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.repair_research_price_day import repair_scope


class ScopeTests(unittest.TestCase):
    def test_explicit_scope_is_not_cohort_expansion(self):
        with patch('daily_valuation.metric_history_backfill._history_admitted',return_value=True), \
             patch('tools.repair_research_price_day.resolve',side_effect=AssertionError('schedule used')):
            scope=repair_scope('000016.SH')
            self.assertEqual(scope['active_codes'],['000016.SH'])
            self.assertEqual(scope['scope'],'explicit_personal_history')

    def test_unsupported_or_unlicensed_identity_rejected(self):
        with patch('daily_valuation.metric_history_backfill._history_admitted',return_value=False):
            for code in ('000016.SH','930903.CSI','000016CSI'):
                with self.assertRaises(ValueError): repair_scope(code)

    def test_default_keeps_existing_schedule_resolver(self):
        with patch('tools.repair_research_price_day.resolve',return_value={'status':'blocked'}) as resolve:
            self.assertEqual(repair_scope(),{'status':'blocked'})
            resolve.assert_called_once_with()
