"""Tests use the downloaded real file and isolated in-memory SQLite only."""
import sqlite3
from contextlib import closing
import unittest
from pathlib import Path
from import_official_membership import read_source, apply, payload, ROOT, AS_OF, CODE

class MembershipTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        source = Path(__file__).parent / "000300cons.xls"
        if not source.exists(): source = ROOT / "data/official_membership/000300-20260828/000300cons.xls"
        cls.members = read_source(source)

    def test_all_members_and_leading_zero(self):
        self.assertEqual(len(self.members), 300)
        self.assertEqual(self.members[0]["code"], "000001")
        self.assertEqual(self.members[0]["name"], "平安银行")
        self.assertTrue(all(set(m) == {"code", "name", "exchange"} for m in self.members))

    def test_idempotent_and_no_price_changes(self):
        with closing(sqlite3.connect(":memory:")) as c:
            c.execute("create table index_daily (value int)")
            c.execute("insert into index_daily values (42)"); c.commit()
            self.assertEqual(apply(c, self.members), payload(self.members))
            self.assertEqual(apply(c, self.members), payload(self.members))
            self.assertEqual(c.execute("select count(*) from index_membership_snapshot").fetchone()[0], 300)
            self.assertEqual(c.execute("select value from index_daily").fetchone()[0], 42)

    def test_conflict_rejected_and_preserved(self):
        with closing(sqlite3.connect(":memory:")) as c:
            apply(c, self.members)
            c.execute("update index_membership_snapshot set stock_name='conflict' where stock_code='000001'"); c.commit()
            with self.assertRaises(ValueError): apply(c, self.members)
            self.assertEqual(c.execute("select stock_name from index_membership_snapshot where stock_code='000001'").fetchone()[0], "conflict")

    def test_unreceipted_rows_rejected(self):
        with closing(sqlite3.connect(":memory:")) as c:
            apply(c, self.members)
            c.execute("delete from index_membership_receipt"); c.commit()
            with self.assertRaises(ValueError): apply(c, self.members)

    def test_changed_candidate_rejected_before_migration(self):
        changed = [dict(m) for m in self.members]
        changed[0]["name"] = "not official"
        with closing(sqlite3.connect(":memory:")) as c:
            with self.assertRaises(ValueError): apply(c, changed)
            self.assertEqual(c.execute("select count(*) from sqlite_master").fetchone()[0], 0)

if __name__ == "__main__": unittest.main()
