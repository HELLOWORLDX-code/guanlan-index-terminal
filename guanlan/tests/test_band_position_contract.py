"""Actual-price brackets are independent of percentile ranks."""
import math
import unittest
import test_history_chart as fixtures
from daily_valuation.chart import band_position


class BandPositionTests(unittest.TestCase):
    def setUp(self):
        self.bands = dict(zip(('q10', 'q30', 'q50', 'q70', 'q90'), (100, 200, 300, 400, 500)))

    def test_every_interval_and_distance(self):
        for close, lo, hi in ((50, None, 10), (150, 10, 30), (250, 30, 50),
                              (350, 50, 70), (450, 70, 90), (550, 90, None)):
            p = band_position(close, self.bands)
            self.assertEqual((p['lowerQuantile'], p['upperQuantile']), (lo, hi))
            self.assertEqual(p['distanceToLowerPoints'], 50 if lo else None)
            self.assertEqual(p['distanceToUpperPoints'], 50 if hi else None)

    def test_exact_and_coincident_lines(self):
        self.assertEqual(band_position(300, self.bands)['matchingQuantiles'], [50])
        p = band_position(200, {**self.bands, 'q50': 200, 'q70': 200})
        self.assertEqual(p['matchingQuantiles'], [30, 50, 70])
        self.assertEqual((p['lowerQuantile'], p['upperQuantile']), (10, 90))
        p = band_position(200, {key: 200 for key in self.bands})
        self.assertEqual(len(p['matchingQuantiles']), 5)
        self.assertIsNone(p['distanceToUpperPoints'])

    def test_invalid_or_unordered(self):
        for invalid in (None, 0, -1, math.nan, math.inf, True, '100'):
            self.assertIsNone(band_position(invalid, self.bands))
            self.assertIsNone(band_position(250, {**self.bands, 'q50': invalid}))
        self.assertIsNone(band_position(250, {**self.bands, 'q50': 501}))

    def test_contract_and_negative_pe(self):
        f = fixtures.ChartTests(); f.setUp()
        rows = fixtures.sample()
        result = f.chart_fixture(rows, metric='pe_ttm', chartMode='valuation_band', calculationMode='current')
        for item in result['items']:
            self.assertEqual(item['bandPosition'], band_position(item['closePrice'], item['bands']))
            self.assertIsNone(item['bandMissingReason'])
        rows[-1]['pe_ttm'] = -2
        item = f.chart_fixture(rows, metric='pe_ttm', chartMode='valuation_band')['latest']
        self.assertIsNone(item['bandPosition'])
        self.assertIsNotNone(item['bandMissingReason'])

    def test_no_price_evidence_or_disabled_bands(self):
        f = fixtures.ChartTests(); f.setUp()
        rows = fixtures.sample()
        rows[-1]['source_date'] = None; rows[-1]['pit_verified'] = False
        item = f.chart_fixture(rows, metric='pb')['latest']
        self.assertIsNone(item['bandPosition'])
        self.assertIn('历史点位', item['bandMissingReason'])
        item = f.chart_fixture(fixtures.sample(), metric='pb', includeBands=False)['latest']
        self.assertIsNone(item['bandPosition'])
        self.assertEqual(item['bandMissingReason'], '未请求估值带')

    def test_latest_research_independent_of_historical_view(self):
        f = fixtures.ChartTests(); f.setUp()
        rows = fixtures.sample()
        full = f.chart_fixture(rows, metric='pb', calculationMode='current')
        past = f.chart_fixture(rows, metric='pe_ttm', endDate=rows[30]['trade_date'])
        self.assertEqual(full['latestResearch'], past['latestResearch'])
        self.assertEqual(past['latestResearch']['tradeDate'], rows[-1]['trade_date'])
        self.assertEqual(past['latest']['tradeDate'], rows[30]['trade_date'])


if __name__ == '__main__':
    unittest.main()
