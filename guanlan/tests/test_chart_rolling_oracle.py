"""Independent multi-year arithmetic checks; fixtures never touch production data."""
from copy import deepcopy
from datetime import date, timedelta
import json
import unittest

from daily_valuation.chart import load_config, series


def history():
    rows = []
    day = date(2012, 1, 2)
    while day <= date(2024, 3, 1):
        if day.weekday() < 5:
            n = len(rows)
            # Repeated, non-monotone values expose tie and window errors.
            rows.append(dict(trade_date=day.isoformat(), pe_ttm=8 + n % 97 / 10,
                             pb=1 + n % 43 / 100, dividend_yield=2 + n % 31 / 10,
                             valid_fields=json.dumps(['pe_ttm', 'pb', 'dividend_yield']),
                             definition_key='stable', pit_verified=True))
        day += timedelta(days=1)
    return rows


def cutoff(day, years):
    """Independent calendar cutoff; do not call the production date helper."""
    if years is None:
        return date.min
    try:
        return day.replace(year=day.year - years)
    except ValueError:
        return date(day.year - years, 2, 28)


class RollingOracleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rows = history()
        cls.config = load_config()
        cls.weights = {'pe_ttm': .4, 'pb': .35, 'dividend_yield': .25}

    def test_five_horizons_match_independent_ranks_and_quantiles(self):
        for period, years in [('1y', 1), ('3y', 3), ('5y', 5), ('10y', 10), ('all', None)]:
            result = series(self.rows, period, 'point_in_time', self.config, self.weights)
            for i in range(300, len(self.rows), 137):
                day = date.fromisoformat(self.rows[i]['trade_date'])
                lower = cutoff(day, years)
                for field in self.weights:
                    values = sorted(r[field] for r in self.rows[:i + 1]
                                    if date.fromisoformat(r['trade_date']) >= lower)
                    actual = result[i]
                    with self.subTest(period=period, day=day, field=field):
                        self.assertEqual(actual['sampleCounts'][field], len(values))
                        rank = sum(v <= self.rows[i][field] for v in values) / len(values) * 100
                        if field == 'dividend_yield':
                            rank = 100 - rank
                        self.assertAlmostEqual(actual['percentiles'][field], rank)
                        for q in (10, 30, 50, 70, 90):
                            position = (len(values) - 1) * q / 100
                            a = int(position)
                            fraction = position - a
                            expected = values[a] * (1 - fraction) + values[min(a + 1, len(values) - 1)] * fraction
                            self.assertAlmostEqual(actual['quantiles'][field][f'q{q}'], expected)

    def test_future_append_preserves_every_prior_rolling_result(self):
        for period in ('1y', '3y', '5y', '10y', 'all'):
            before = series(self.rows[:1700], period, 'point_in_time', self.config, self.weights)
            after = series(self.rows, period, 'point_in_time', self.config, self.weights)
            self.assertEqual(before, after[:1700], period)

    def test_period_switch_changes_sample_and_rank_without_changing_dates(self):
        results = [series(self.rows, p, 'point_in_time', self.config, self.weights)
                   for p in ('1y', '3y', '5y', '10y', 'all')]
        counts = [r[-1]['sampleCounts']['pe_ttm'] for r in results]
        self.assertEqual(counts, sorted(set(counts)))
        self.assertEqual(len(set(r[-1]['percentiles']['pe_ttm'] for r in results)), 5)
        expected_dates = [r['trade_date'] for r in self.rows]
        for result in results:
            self.assertEqual([r['tradeDate'] for r in result], expected_dates)

    def test_current_view_horizon_is_fixed_and_respects_period(self):
        results = [series(self.rows, period, 'current', self.config, self.weights)
                   for period in ('1y', '3y', '5y', '10y', 'all')]
        counts = [result[0]['sampleCounts']['pe_ttm'] for result in results]
        self.assertEqual(counts, sorted(set(counts)))
        for result in results:
            self.assertEqual(len({row['sampleCounts']['pe_ttm'] for row in result}), 1)
            self.assertEqual([row['tradeDate'] for row in result],
                             [row['trade_date'] for row in self.rows])

    def test_leap_day_window_includes_february_28_boundary(self):
        result = series(self.rows, '1y', 'point_in_time', self.config, self.weights)
        i = next(i for i, r in enumerate(self.rows) if r['trade_date'] == '2024-02-29')
        expected = sum('2023-02-28' <= r['trade_date'] <= '2024-02-29' for r in self.rows)
        self.assertEqual(result[i]['sampleCounts']['pe_ttm'], expected)

    def test_nonpositive_and_unverified_rows_do_not_enter_pit_sample(self):
        rows = deepcopy(self.rows)
        for i, r in enumerate(rows):
            if i % 7 == 0:
                r['pe_ttm'] = -5
            if i % 11 == 0:
                r['pit_verified'] = False
        result = series(rows, '1y', 'point_in_time', self.config, self.weights)
        for i in range(len(rows) - 40, len(rows)):
            r = rows[i]
            if r['pe_ttm'] <= 0 or not r['pit_verified']:
                self.assertIsNone(result[i]['percentiles']['pe_ttm'])
                self.assertEqual(result[i]['quantiles']['pe_ttm'], {})
                continue
            lower = cutoff(date.fromisoformat(r['trade_date']), 1).isoformat()
            values = [p['pe_ttm'] for p in rows[:i + 1]
                      if p['trade_date'] >= lower and p['pit_verified'] and p['pe_ttm'] > 0]
            self.assertEqual(result[i]['sampleCounts']['pe_ttm'], len(values))
            self.assertAlmostEqual(result[i]['percentiles']['pe_ttm'],
                                   sum(v <= r['pe_ttm'] for v in values) * 100 / len(values))


if __name__ == '__main__':
    unittest.main()
