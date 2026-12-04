import json
import sqlite3
import unittest
from datetime import date
from daily_valuation.metric_history_backfill import validate,save,fetch,read_snapshots
from daily_valuation.store import migrate


class MetricHistoryBackfillTests(unittest.TestCase):
    def setUp(self):
        self.db=sqlite3.connect(":memory:")
        migrate(self.db)
        self.db.execute("CREATE TABLE index_metrics_daily(code TEXT,metric TEXT,trade_date TEXT,value REAL,receipt_digest TEXT)")
        self.db.execute("INSERT INTO index_metrics_daily VALUES('000300.CSI','PB','20260828',1.4,'')")
        self.db.executemany("INSERT INTO daily_research_calendar VALUES('SSE',?,?, 'fixture','receipt')",[("2026-08-28",1),("2026-08-29",0),("2026-08-30",0)])
        self.db.commit()
        self.start,self.end=date(2026,8,28),date(2026,8,30)
        self.rows=[dict(ts_code="000300.SH",trade_date="20260828",pe=14.,pe_ttm=13.,pb=1.4)]

    def tearDown(self): self.db.close()

    def test_append_snapshot_keeps_old_values_and_separates_pe(self):
        result=save(self.db,self.rows,"000300.CSI",self.start,self.end)
        self.assertEqual(result["legacy_comparison"],dict(exact=1,different=0,missing_legacy=1))
        self.assertEqual(result["missing_source_days"],[])
        save(self.db,self.rows,"000300.CSI",self.start,self.end)
        self.assertEqual(self.db.execute("SELECT count(*) FROM daily_research_metric_snapshot").fetchone()[0],1)
        self.assertEqual(self.db.execute("SELECT count(*) FROM daily_research_metric_fetch_receipt").fetchone()[0],2)
        payload=json.loads(self.db.execute("SELECT payload FROM daily_research_metric_snapshot").fetchone()[0])
        self.assertEqual(payload["basis"],"source_snapshot_not_pit")
        self.assertNotEqual(payload["rows"][0]["pe"],payload["rows"][0]["pe_ttm"])
        self.assertEqual(self.db.execute("SELECT value FROM index_metrics_daily").fetchone()[0],1.4)

    def test_changed_value_is_reported_without_replacing_legacy(self):
        self.rows[0]["pb"]=1.4001
        self.assertEqual(save(self.db,self.rows,"000300.CSI",self.start,self.end)["legacy_comparison"]["different"],1)
        self.assertEqual(self.db.execute("SELECT value FROM index_metrics_daily").fetchone()[0],1.4)

    def test_missing_days_are_not_fabricated(self):
        result=save(self.db,[],"000300.CSI",self.start,self.end)
        self.assertEqual(result["missing_source_days"],["20260828"])

    def test_closed_date_rejected(self):
        self.rows[0]["trade_date"]="20260829"
        with self.assertRaisesRegex(ValueError,"history_contains_closed_dates"):
            save(self.db,self.rows,"000300.CSI",self.start,self.end)

    def test_invalid_rows_rejected(self):
        for field,value in (("pe_ttm",float("nan")),("pb",True),("ts_code","000905.SH"),("trade_date","20260230")):
            with self.subTest(field=field),self.assertRaises(ValueError):
                validate([dict(self.rows[0],**{field:value})],"000300.CSI",self.start,self.end)
        with self.assertRaises(ValueError):
            validate(self.rows*2,"000300.CSI",self.start,self.end)

    def test_null_and_negative_retained_not_zero_imputed(self):
        row=dict(self.rows[0],pe_ttm=-2.,pb=None)
        self.assertEqual(validate([row],"000300.CSI",self.start,self.end)[0],row)

    def test_unauthorized_no_network(self):
        with self.assertRaisesRegex(ValueError,"history_authorization"):
            fetch("000300.CSI",self.start,self.end)

    def test_verified_reader_rejects_tampered_payload(self):
        save(self.db,self.rows,"000300.CSI",self.start,self.end)
        self.assertEqual(read_snapshots(self.db,"000300.CSI")["2026-08-28"]["pe_ttm"],13.)
        self.assertEqual(read_snapshots(self.db,"000905.CSI"),{})
        self.db.execute("UPDATE daily_research_metric_snapshot SET payload=replace(payload,'13.0','99.0')")
        self.assertEqual(read_snapshots(self.db,"000300.CSI"),{})

    def snapshot_at(self, value, fetched_at):
        result = save(self.db, [dict(self.rows[0], pe_ttm=value)],
                      "000300.CSI", self.start, self.end)
        self.db.execute("UPDATE daily_research_metric_snapshot SET fetched_at=? WHERE digest=?",
                        (fetched_at, result["digest"]))
        return result["digest"]

    def test_latest_snapshot_uses_instant_not_timezone_text(self):
        # 08:30 UTC is newer than 16:00 China time (08:00 UTC), despite
        # its timestamp sorting earlier as a string.
        self.snapshot_at(13., "2026-08-31T16:00:00+08:00")
        latest = self.snapshot_at(14., "2026-08-31T08:30:00+00:00")
        before = self.db.total_changes
        result = read_snapshots(self.db, "000300.CSI")["2026-08-28"]
        self.assertEqual(result["pe_ttm"], 14.)
        self.assertEqual(result["receipt_digest"], latest)
        self.assertEqual(self.db.total_changes, before)

    def test_timezone_negative_offset_selects_newer_instant(self):
        self.snapshot_at(13., "2026-08-31T08:00:00+00:00")
        self.snapshot_at(14., "2026-08-31T04:00:00-05:00")
        self.assertEqual(read_snapshots(self.db, "000300.CSI")["2026-08-28"]["pe_ttm"], 14.)

    def test_ambiguous_or_invalid_fetch_time_does_not_override_valid(self):
        for timestamp in ("2026-08-31T23:00:00", "2026-08-31", "not-a-time"):
            with self.subTest(timestamp=timestamp):
                self.db.execute("DROP TABLE IF EXISTS daily_research_metric_snapshot")
                self.snapshot_at(13., "2026-08-31T08:00:00+00:00")
                self.snapshot_at(99., timestamp)
                result = read_snapshots(self.db, "000300.CSI")["2026-08-28"]
                self.assertEqual(result["pe_ttm"], 13.)

    def test_equivalent_instants_use_digest_tie_break_not_offset_text(self):
        a = self.snapshot_at(13., "2026-08-31T16:00:00+08:00")
        b = self.snapshot_at(14., "2026-08-31T08:00:00+00:00")
        result = read_snapshots(self.db, "000300.CSI")["2026-08-28"]
        self.assertEqual(result["receipt_digest"], max(a, b))
        # Reformatting the same instant cannot change the selected version.
        self.db.execute("UPDATE daily_research_metric_snapshot SET fetched_at='2026-08-31T08:00:00Z'")
        again = read_snapshots(self.db, "000300.CSI")["2026-08-28"]
        self.assertEqual(result["receipt_digest"], again["receipt_digest"])
