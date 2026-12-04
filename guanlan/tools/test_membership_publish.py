import json
import sqlite3
import unittest
from datetime import datetime, timezone
from import_official_membership import ROOT, apply, read_source
from publish_membership_snapshot import build_payload
from check_official_membership import journal

class PublisherTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        apply(self.db, read_source(ROOT / "data/official_membership/000300-20260828/000300cons.xls"))
        self.now = datetime(2026,8,31,5,tzinfo=timezone.utc)

    def test_database_projection_preserved(self):
        doc = json.loads(build_payload(self.db, self.now))
        self.assertEqual(doc["membership"]["asOf"], "2026-08-28")
        self.assertEqual(len(doc["membership"]["members"]), 300)
        self.assertIsNone(doc["check"])

    def record(self, **changes):
        from import_official_membership import SOURCE_HASH
        row = {"runId":"test", "checkedAt":"2026-08-31T12:00:00+08:00", "mode":"online",
            "status":"unchanged", "sourceDate":"2026-08-28", "acceptedDate":"2026-08-28", "sourceSha256":SOURCE_HASH}
        row.update(changes)
        journal(self.db, row)

    def test_valid_check_is_separate_from_source_date(self):
        self.record()
        doc = json.loads(build_payload(self.db,self.now))
        self.assertEqual(doc["check"]["checkedAt"], "2026-08-31T12:00:00+08:00")
        self.assertEqual(doc["membership"]["asOf"], "2026-08-28")

    def test_failure_retains_members(self):
        self.record(status="fetch_failed", sourceDate=None, sourceSha256=None)
        doc = json.loads(build_payload(self.db,self.now))
        self.assertEqual(doc["check"]["status"], "fetch_failed")
        self.assertEqual(len(doc["membership"]["members"]), 300)

    def test_bad_source_check_rejected(self):
        self.record(sourceSha256="F"*64)
        with self.assertRaises(ValueError): build_payload(self.db,self.now)

    def test_future_check_rejected(self):
        self.record(checkedAt="2026-09-01T12:00:00+08:00")
        with self.assertRaises(ValueError): build_payload(self.db,self.now)

    def test_modified_database_rejected(self):
        self.db.execute("update index_membership_snapshot set stock_name='changed' where stock_code='000001'")
        self.db.commit()
        with self.assertRaises(ValueError): build_payload(self.db,self.now)

if __name__ == "__main__": unittest.main()
