"""Real baseline plus isolated version-change fixtures; no live database writes."""
import copy
import sqlite3
import unittest

from import_official_membership import read_source, ROOT, SOURCE_HASH, PROJECTION_HASH
from membership_store import append_snapshot, compare, digest, payload


class VersionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.members = read_source(ROOT / "data/official_membership/000300-20260828/000300cons.xls")

    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.put("2026-08-28")

    def put(self, day, members=None, checked="2026-08-31"):
        rows = self.members if members is None else members
        return append_snapshot(self.db, as_of=day, checked_on=checked,
            source_hash=SOURCE_HASH, expected_projection_hash=digest(payload(day, SOURCE_HASH, rows)), members=rows)

    def count(self):
        return self.db.execute("select count(*) from index_membership_snapshot").fetchone()[0]

    def test_real_projection_unchanged(self):
        self.assertEqual(digest(self.put("2026-08-28").projection), PROJECTION_HASH)

    def test_same_source_does_not_become_today(self):
        result = self.put("2026-08-28")
        self.assertFalse(result.inserted)
        self.assertEqual(result.as_of, "2026-08-28")
        self.assertEqual(self.count(), 300)

    def test_new_date_same_members_retains_both(self):
        result = self.put("2026-08-31")
        self.assertTrue(result.inserted)
        self.assertEqual(result.previous_as_of, "2026-08-28")
        self.assertEqual(result.changes.added, ())
        self.assertEqual(result.changes.removed, ())
        self.assertEqual(self.count(), 600)

    def test_repeat_new_version_diff_is_stable(self):
        rows = copy.deepcopy(self.members)
        removed = rows[0]["code"]
        rows[0]["code"] = "999999"  # Explicit test-only replacement, never persisted live.
        rows[1]["name"] = "测试更名"
        first = self.put("2026-08-31", rows)
        second = self.put("2026-08-31", rows)
        self.assertEqual(first.changes, second.changes)
        self.assertEqual(first.changes.added, ("999999",))
        self.assertEqual(first.changes.removed, (removed,))
        self.assertEqual(first.changes.renamed, (rows[1]["code"],))
        self.assertEqual(self.count(), 600)

    def test_same_names_different_codes_not_merged(self):
        rows = copy.deepcopy(self.members)
        rows[0]["name"] = rows[1]["name"]
        self.assertEqual(compare(self.members, rows).renamed, (rows[0]["code"],))

    def test_exchange_change_separate(self):
        rows = copy.deepcopy(self.members)
        rows[0]["exchange"] = "上海证券交易所"
        self.assertEqual(compare(self.members, rows).exchange_changed, (rows[0]["code"],))

    def test_future_date_rejected(self):
        with self.assertRaisesRegex(ValueError, "future"):
            self.put("2026-09-01")
        self.assertEqual(self.count(), 300)

    def test_backdated_new_version_rejected(self):
        with self.assertRaisesRegex(ValueError, "Backdated"):
            self.put("2026-08-27")
        self.assertEqual(self.count(), 300)

    def test_same_day_correction_does_not_overwrite(self):
        rows = copy.deepcopy(self.members)
        rows[0]["name"] = "测试更名"
        with self.assertRaisesRegex(ValueError, "no overwrite"):
            self.put("2026-08-28", rows)
        self.assertEqual(self.put("2026-08-28").projection, payload("2026-08-28", SOURCE_HASH, self.members))

    def test_duplicate_partial_extra_fields_rejected(self):
        duplicate = copy.deepcopy(self.members)
        duplicate[1]["code"] = duplicate[0]["code"]
        extra = copy.deepcopy(self.members)
        extra[0]["weight"] = 1
        for rows in [duplicate, self.members[:-1], extra]:
            with self.subTest(rows=len(rows)), self.assertRaises(ValueError):
                self.put("2026-08-31", rows)
        self.assertEqual(self.count(), 300)

    def test_corrupt_baseline_blocks_new_version(self):
        self.db.execute("update index_membership_snapshot set stock_name='corrupted' where stock_code='000001'")
        self.db.commit()
        with self.assertRaisesRegex(ValueError, "receipt mismatch"):
            self.put("2026-08-31")
        self.assertEqual(self.count(), 300)

    def test_partial_insert_rolls_back_receipt_and_rows(self):
        self.db.execute("""create trigger injected_failure before insert on index_membership_snapshot
            when NEW.as_of='2026-08-31' and NEW.stock_code='000002'
            begin select raise(ABORT, 'test storage failure'); end""")
        with self.assertRaises(sqlite3.IntegrityError):
            self.put("2026-08-31")
        self.assertEqual(self.count(), 300)
        self.assertEqual(self.db.execute("select count(*) from index_membership_receipt").fetchone()[0], 1)

    def test_caller_transaction_not_rolled_back(self):
        self.db.execute("create table unrelated(value int)")
        self.db.execute("insert into unrelated values(7)")
        with self.assertRaisesRegex(ValueError, "Caller transaction"):
            self.put("2026-08-31")
        self.assertTrue(self.db.in_transaction)
        self.assertEqual(self.db.execute("select value from unrelated").fetchone()[0], 7)


if __name__ == "__main__":
    unittest.main()
