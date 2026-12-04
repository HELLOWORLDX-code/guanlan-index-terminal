"""Offline test fixtures only; these values are never shipped to production DBs."""
import json
import math
from pathlib import Path
import sqlite3
import sys
import unittest
from datetime import date, timedelta


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from daily_valuation.engine import Model, Observation, calculate, iso_date, number, years_before
from daily_valuation.service import completeness
from daily_valuation.service import history
from daily_valuation.store import migrate, upsert


def obs(day, value, **kwargs):
    return Observation(day, {"pe_ttm": value}, kwargs.get("definition", "a"), kwargs.get("pit", True), frozenset({"pe_ttm"}))


class CalculationTests(unittest.TestCase):
    def setUp(self):
        self.model = Model("test", {"pe_ttm": 1}, min_samples=2)

    def test_independent_empirical_cdf(self):
        values = [13, 11, 13, 20, 8, 17, 17, 5, 21, 15]
        rows = [obs((date(2024, 1, 2) + timedelta(days=i)).isoformat(), v) for i, v in enumerate(values)]
        calculated = calculate(rows, self.model, "all")
        for i in range(1, len(values)):
            expected = sum(v <= values[i] for v in values[:i+1]) * 100 / (i+1)
            self.assertAlmostEqual(expected, calculated[i]["percentiles"]["pe_ttm"])

    def test_future_values_do_not_change_past(self):
        rows = [obs("2024-01-02", 10), obs("2024-01-03", 20)]
        before = calculate(rows, self.model, "all")
        after = calculate(rows + [obs("2024-01-04", 1000)], self.model, "all")
        self.assertEqual(before, after[:2])

    def test_current_perspective_differs_explicitly(self):
        rows = [obs("2024-01-02", 10), obs("2024-01-03", 20), obs("2024-01-04", 100)]
        pit = calculate(rows, self.model, "all")
        current = calculate(rows, self.model, "all", "current")
        self.assertEqual(100, pit[1]["percentiles"]["pe_ttm"])
        self.assertAlmostEqual(200/3, current[1]["percentiles"]["pe_ttm"])

    def test_invalid_values_never_zero(self):
        for value in [None, float("nan"), float("inf"), -5, 0, True, "bad"]:
            self.assertIsNone(number(value, "pe_ttm"))
        self.assertEqual(0, number(0, "dividend_yield"))

    def test_negative_pe_excluded(self):
        result = calculate([obs("2024-01-02", 10), obs("2024-01-03", -1)], self.model, "all")
        self.assertIsNone(result[1]["valuation_score"])

    def test_definition_break_not_mixed(self):
        result = calculate([obs("2024-01-02", 10), obs("2024-01-03", 20, definition="b")], self.model, "all")
        self.assertIsNone(result[1]["valuation_score"])

    def test_unverified_pit_not_used(self):
        result = calculate([obs("2024-01-02", 10, pit=False), obs("2024-01-03", 20)], self.model, "all")
        self.assertIsNone(result[1]["valuation_score"])

    def test_duplicate_rejected(self):
        with self.assertRaises(ValueError):
            calculate([obs("2024-01-02", 10), obs("2024-01-02", 12)], self.model, "all")

    def test_calendar_windows_and_leap_day(self):
        self.assertEqual("2023-02-28", years_before("2024-02-29", 1))
        rows = [obs("2022-01-03", 10), obs("2023-12-29", 20), obs("2024-01-03", 30)]
        result = calculate(rows, self.model, "1y")
        self.assertEqual(2, result[-1]["sample_counts"]["pe_ttm"])
        self.assertEqual(3, calculate(rows, self.model, "3y")[-1]["sample_counts"]["pe_ttm"])

    def test_dates_not_interpolated(self):
        rows = [obs("2024-01-05", 10), obs("2024-01-08", 20)]
        self.assertEqual([r.trade_date for r in rows], [r["trade_date"] for r in calculate(rows, self.model, "all")])

    def test_dividend_direction(self):
        rows = [Observation(d, {"dividend_yield": v}, "a", True, frozenset({"dividend_yield"}))
                for d, v in [("2024-01-02", 2), ("2024-01-03", 4)]]
        result = calculate(rows, Model("div-test", {"dividend_yield": 1}, 2), "all")[-1]
        self.assertEqual(0, result["composite_percentile"])
        self.assertEqual("极度低估", result["valuation_level"])

    def test_model_does_not_silently_change_to_pb(self):
        model = Model("div-test", {"dividend_yield": .8, "pb": .2}, 2)
        rows = [Observation(d, {"pb": v}, "a", True, frozenset({"pb"})) for d,v in [("2024-01-02",1),("2024-01-03",2)]]
        self.assertIsNone(calculate(rows, model, "all")[-1]["valuation_level"])


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        migrate(self.db)

    def tearDown(self):
        self.db.close()

    def test_migration_idempotent(self):
        migrate(self.db)
        self.assertEqual(1, self.db.execute("SELECT COUNT(*) FROM daily_research_schema").fetchone()[0])

    def test_migration_adds_generic_source_pe_without_rebuilding_existing_rows(self):
        legacy = sqlite3.connect(":memory:")
        try:
            legacy.execute(
                """CREATE TABLE daily_research_record(
                    index_code TEXT NOT NULL, index_name TEXT NOT NULL,
                    trade_date TEXT NOT NULL, close_price REAL, pe_ttm REAL,
                    pe_lyr REAL, pb REAL, ps_ttm REAL, dividend_yield REAL,
                    data_source TEXT NOT NULL, source_date TEXT, calculated_at TEXT,
                    updated_at TEXT, data_status TEXT NOT NULL, missing_reason TEXT NOT NULL,
                    definition_key TEXT NOT NULL, pit_verified INTEGER NOT NULL DEFAULT 0,
                    valid_fields TEXT NOT NULL, input_digest TEXT NOT NULL,
                    PRIMARY KEY(index_code,trade_date))"""
            )
            legacy.execute(
                """INSERT INTO daily_research_record VALUES(
                    '000300.CSI','沪深300','2026-08-31',4600,13,NULL,1.5,NULL,NULL,
                    'fixture','2026-08-31',NULL,NULL,'pending','{}','',0,'[]','digest')"""
            )
            migrate(legacy)
            columns = {row[1] for row in legacy.execute("PRAGMA table_info(daily_research_record)")}
            self.assertIn("pe_source", columns)
            self.assertEqual(
                (4600.0, 13.0, 1.5, None),
                legacy.execute(
                    "SELECT close_price,pe_ttm,pb,pe_source FROM daily_research_record"
                ).fetchone(),
            )
            migrate(legacy)
            self.assertEqual(1, legacy.execute("SELECT COUNT(*) FROM daily_research_record").fetchone()[0])
        finally:
            legacy.close()

    def test_unknown_calendar_not_monday_friday(self):
        result = completeness(self.db, [], "2024-01-01", "2024-01-08")
        self.assertIsNone(result["expectedTradingDays"])
        self.assertIsNone(result["missingTradingDays"])

    def test_weekend_and_holiday_not_missing(self):
        self.db.executemany("INSERT INTO daily_research_calendar VALUES('SSE',?,?,'test','fixture')",
                            [("2024-01-05",1),("2024-01-06",0),("2024-01-07",0),("2024-01-08",1)])
        result = completeness(self.db, [{"trade_date":"2024-01-05", "data_status":"pending"}], "2024-01-05", "2024-01-08")
        self.assertEqual(["2024-01-08"], result["missingDates"])
        self.assertEqual(2, result["expectedTradingDays"])

    def test_idempotent_updates_keep_revision_and_invalidate_cache(self):
        row = {"index_code":"000300.CSI", "index_name":"test", "trade_date":"2024-01-02", "close_price":10,
               "data_source":"fixture", "data_status":"pending", "missing_reason":"{}", "definition_key":"a",
               "valid_fields":"[]", "input_digest":"first"}
        with self.db:
            self.assertEqual(1, upsert(self.db, [row]))
            self.assertEqual(0, upsert(self.db, [row]))
            self.assertEqual(1, upsert(self.db, [dict(row, close_price=11, input_digest="second")]))
        self.assertEqual(1, self.db.execute("SELECT COUNT(*) FROM daily_research_record").fetchone()[0])
        self.assertEqual(1, self.db.execute("SELECT COUNT(*) FROM daily_research_revision").fetchone()[0])
        self.assertEqual(2, self.db.execute("SELECT generation FROM daily_research_generation").fetchone()[0])


class QueryTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.db.executescript("""
            CREATE TABLE index_catalog(code TEXT PRIMARY KEY,name TEXT);
            INSERT INTO index_catalog VALUES('000300.CSI','test fixture');
            CREATE TABLE index_daily(code TEXT,trade_date TEXT,close REAL,source TEXT,quality_status TEXT,
                                     receipt_digest TEXT,fetched_at TEXT,variant TEXT);
            CREATE TABLE index_metrics_daily(code TEXT,trade_date TEXT,metric TEXT);
        """)
        self.db.executemany("INSERT INTO index_daily VALUES('000300.CSI',?,?,'fixture','retained',NULL,'2024-01-08T18:00:00','PR')",
                            [("20240104",10),("20240105",11),("20240108",12)])

    def tearDown(self):
        self.db.close()

    def test_daily_query_does_not_fill_weekend(self):
        response = history(self.db,"000300.CSI",end="2024-01-08")
        self.assertEqual(["2024-01-04","2024-01-05","2024-01-08"], [r["tradeDate"] for r in response["items"]])
        self.assertEqual("daily",response["frequency"])

    def test_unknown_metrics_are_null_not_zero_or_stale(self):
        response = history(self.db,"000300.CSI",end="2024-01-08")
        for item in response["items"]:
            for key in ["peTtm","pb","dividendYield","compositePercentile","valuationLevel"]:
                self.assertIsNone(item[key])
            self.assertEqual("pending", item["dataStatus"])
            self.assertIsNone(item["sourceDate"])
        json.dumps(response, allow_nan=False)

    def test_range_keeps_exact_daily_values(self):
        response = history(self.db,"000300.CSI",start="2024-01-05",end="2024-01-08")
        self.assertEqual([11,12], [r["closePrice"] for r in response["items"]])

    def test_reversed_range_rejected(self):
        with self.assertRaises(ValueError):
            history(self.db,"000300.CSI",start="2024-01-08",end="2024-01-05")

    def test_prohibited_identity(self):
        with self.assertRaises(ValueError):
            history(self.db,"930903.CSI")


if __name__ == "__main__":
    unittest.main()
