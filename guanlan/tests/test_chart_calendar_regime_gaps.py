"""Calendar-confirmed gaps split regimes without manufacturing daily values."""
from pathlib import Path
import sys
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from daily_valuation.chart import chart, load_config, segments
from test_history_chart import sample


class CalendarRegimeGapTests(unittest.TestCase):
    def test_chart_selects_calendar_from_resolved_identity(self):
        for code, exchange in [('399006.SZ','SZSE'),('000016.SH','SSE'),('000300.CSI','SSE')]:
            with self.subTest(code=code), \
                 patch('daily_valuation.chart.resolve', return_value=(code,'fixture')), \
                 patch('daily_valuation.chart.read_rows', return_value=sample(100)), \
                 patch('daily_valuation.chart.resolve_model', return_value=None), \
                 patch('daily_valuation.chart.completeness', return_value={}) as coverage:
                chart(None,code.split('.')[0],{'metric':'pe_ttm','calculationMode':'current'})
                self.assertEqual(coverage.call_args.args[-1],exchange)

    def setUp(self):
        self.config = load_config()
        self.items = [dict(tradeDate=day, percentile=20, valuationLevel='低估', closePrice=price)
                      for day, price in [('2024-01-05', 100), ('2024-01-08', 101),
                                         ('2024-01-10', 102), ('2024-01-11', 103)]]

    def test_confirmed_gap_splits_same_level_and_current_duration(self):
        groups, stats = segments(self.items, self.config, ['2024-01-09'])
        self.assertEqual([g['tradingDays'] for g in groups], [2, 2])
        self.assertEqual(groups[1]['startDate'], '2024-01-10')
        self.assertEqual(stats['currentDuration'], 2)
        self.assertAlmostEqual(groups[1]['indexReturn'], (103 / 102 - 1) * 100)
        # Existing statistics explicitly use observed price days, not fake rows.
        self.assertEqual(stats['低估']['tradingDays'], 4)
        self.assertEqual(stats['missingTradingDays'], 0)

    def test_elapsed_weekend_without_confirmed_gap_stays_contiguous(self):
        groups, _ = segments(self.items[:2], self.config)
        self.assertEqual(len(groups), 1)
        self.assertEqual(groups[0]['tradingDays'], 2)

    def test_external_gaps_and_duplicates_do_not_change_observed_groups(self):
        groups, _ = segments(self.items, self.config,
                             ['2023-12-29', '2024-01-09', '2024-01-09', '2024-02-01'])
        self.assertEqual([g['tradingDays'] for g in groups], [2, 2])

    def test_chart_uses_only_complete_calendar_and_preserves_items(self):
        rows = sample(100)
        removed = rows.pop(75)['trade_date']
        # Constant valid multiples yield one common level after sample warmup.
        for row in rows:
            row['pe_ttm'] = 12
        with patch('daily_valuation.chart.resolve', return_value=('fixture', 'fixture')), \
             patch('daily_valuation.chart.read_rows', return_value=rows), \
             patch('daily_valuation.chart.resolve_model', return_value=None), \
             patch('daily_valuation.chart.completeness') as coverage:
            coverage.return_value = {'calendarStatus': 'normal', 'historicalMissingDates': [removed], 'pendingCurrentDates': []}
            good = chart(None, 'fixture', {'metric': 'pe_ttm', 'calculationMode': 'current'})
            coverage.return_value = {'calendarStatus': 'normal', 'historicalMissingDates': [], 'pendingCurrentDates': [removed]}
            pending = chart(None, 'fixture', {'metric': 'pe_ttm', 'calculationMode': 'current'})
            coverage.return_value = {'calendarStatus': 'incomplete', 'historicalMissingDates': [removed], 'pendingCurrentDates': []}
            unknown = chart(None, 'fixture', {'metric': 'pe_ttm', 'calculationMode': 'current'})
        self.assertEqual([s['tradingDays'] for s in good['valuationSegments']], [75, 24])
        self.assertEqual(len(pending['valuationSegments']), 1)
        self.assertEqual(len(unknown['valuationSegments']), 1)
        # calculatedAt identifies the request calculation, not a financial
        # input. Calendar completeness may change segment boundaries only;
        # every dated market and valuation field must remain identical.
        financial = lambda items: [
            {key: value for key, value in item.items() if key != 'calculatedAt'}
            for item in items
        ]
        self.assertEqual(financial(good['items']), financial(unknown['items']))
        self.assertNotIn(removed, [item['tradeDate'] for item in good['items']])


if __name__ == '__main__':
    unittest.main()
