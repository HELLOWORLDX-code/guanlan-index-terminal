"""Offline admission tests: isolated SQLite and temporary artifacts only.

The newer-date case mocks the parser boundary, not a live source publication.
Real baseline XLS parsing is separately exercised without any network access.
"""
import base64
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

import membership_admission as admission
import check_official_membership as checker
from membership_source import parse, ParsedMembership
from membership_store import CODE, _read, append_snapshot, payload, digest
from import_official_membership import ROOT, apply, read_source
from publish_membership_snapshot import build_payload


class AdmissionTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.raw = (ROOT / "data/official_membership/000300-20260828/000300cons.xls").read_bytes()
        self.parsed = parse(self.raw, "2026-08-31")
        self.now = datetime(2026, 8, 31, 5, tzinfo=timezone.utc)
        apply(self.db, self.parsed.members)

    def admit(self, raw=None):
        return admission.admit_download(self.db, self.raw if raw is None else raw,
            fetched_at=self.now, artifact_root=self.root)

    def validate(self, result):
        admission.validate_admitted_version(self.db, result.as_of,
            result.projection, self.root, self.now)

    def test_real_baseline_roundtrip_and_repeat(self):
        first = self.admit()
        self.assertFalse(first.inserted)
        self.validate(first)
        second = self.admit()
        self.assertEqual(first.projection, second.projection)
        self.assertEqual(self.db.execute("SELECT count(*) FROM index_membership_admission").fetchone()[0], 1)
        self.assertEqual(self.db.execute("SELECT count(*) FROM index_membership_snapshot").fetchone()[0], 300)

    def test_wrong_source_rejected(self):
        with self.assertRaises(ValueError):
            admission.admit_download(self.db, self.raw, fetched_at=self.now,
                artifact_root=self.root, source_url="https://example.invalid/cons.xls")

    def test_naive_time_rejected(self):
        with self.assertRaises(ValueError):
            admission.admit_download(self.db, self.raw, fetched_at=self.now.replace(tzinfo=None), artifact_root=self.root)

    def test_corrupt_receipt_rejected(self):
        result = self.admit()
        self.db.execute("UPDATE index_membership_admission SET protected_receipt=?", (base64.b64encode(b"broken").decode(),))
        self.db.commit()
        with self.assertRaises((OSError, ValueError)):
            self.validate(result)

    def test_certificate_projection_mismatch_rejected(self):
        self.admit()
        encrypted = self.db.execute("SELECT protected_receipt FROM index_membership_admission").fetchone()[0]
        with self.assertRaises(ValueError):
            admission.verify_receipt(encrypted, as_of=self.parsed.as_of,
                source_hash=self.parsed.source_hash, projection_hash="F" * 64, now=self.now)

    def test_missing_source_rejected(self):
        result = self.admit()
        (self.root / "000300-20260828/000300cons.xls").unlink()
        with self.assertRaises(OSError): self.validate(result)

    def test_conflicting_source_never_overwritten(self):
        target = self.root / "000300-20260828/000300cons.xls"
        target.parent.mkdir()
        target.write_bytes(b"existing evidence")
        with self.assertRaises(ValueError): self.admit()
        self.assertEqual(target.read_bytes(), b"existing evidence")

    def test_receipt_failure_rolls_back_new_version(self):
        encoded = payload("2026-08-31", self.parsed.source_hash, self.parsed.members)
        def fail(db):
            db.execute("CREATE TABLE must_rollback (id INTEGER)")
            raise ValueError("receipt write failed")
        with self.assertRaises(ValueError):
            append_snapshot(self.db, as_of="2026-08-31", checked_on="2026-08-31",
                source_hash=self.parsed.source_hash, expected_projection_hash=digest(encoded),
                members=self.parsed.members, before_commit=fail)
        self.assertEqual(self.db.execute("SELECT count(*) FROM index_membership_snapshot").fetchone()[0], 300)
        self.assertIsNone(self.db.execute("SELECT name FROM sqlite_master WHERE name='must_rollback'").fetchone())
        self.assertIsNone(_read(self.db, "2026-08-31"))

    def test_local_file_mode_cannot_admit(self):
        with self.assertRaises(ValueError):
            checker.check(self.db, loader=lambda: self.raw, mode="local_file", now=self.now,
                artifact_dir=self.root / "check_artifacts", accept_update=True)

    def test_custom_loader_cannot_admit(self):
        with self.assertRaises(ValueError):
            checker.check(self.db, loader=lambda: self.raw, mode="online", now=self.now,
                artifact_dir=self.root / "check_artifacts", accept_update=True)

    def test_new_version_through_update_and_publish(self):
        # Isolated parser-boundary fixture; never written to the live database.
        future_raw = b"new-date-test-fixture"
        members = [dict(m) for m in self.parsed.members]
        members[0]["name"] = "test rename"
        parsed = ParsedMembership("2026-08-31", digest(future_raw), members)
        with patch.object(checker, "fetch", return_value=future_raw) as fetch, \
             patch.object(checker, "parse", return_value=parsed), \
             patch.object(admission, "parse", return_value=parsed):
            result = checker.check(self.db, loader=fetch, mode="online", now=self.now,
                artifact_dir=self.root / "check_artifacts", accept_update=True)
            self.assertEqual(result["status"], "updated")
            self.assertEqual(result["changes"]["renamed"], (members[0]["code"],))
            published = json.loads(build_payload(self.db, self.now, self.root))
            self.assertEqual(published["membership"]["asOf"], "2026-08-31")
            self.assertEqual(published["check"]["status"], "updated")
        self.assertEqual(self.db.execute("SELECT count(*) FROM index_membership_snapshot").fetchone()[0], 600)
        self.assertEqual(_read(self.db, "2026-08-28")[1], self.parsed.members)

    def test_update_receipt_failure_is_reported_and_preserves_old(self):
        with patch.object(checker, "fetch", return_value=self.raw) as fetch, \
             patch.object(admission, "_protect", side_effect=OSError("protection failed")):
            result = checker.check(self.db, loader=fetch, mode="online", now=self.now,
                artifact_dir=self.root / "check_artifacts", accept_update=True)
        self.assertEqual(result["status"], "admission_failed")
        self.assertEqual(_read(self.db, "2026-08-28")[1], self.parsed.members)


if __name__ == "__main__": unittest.main()
