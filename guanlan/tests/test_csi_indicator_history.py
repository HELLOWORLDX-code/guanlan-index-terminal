from datetime import date
import json
from pathlib import Path
import tempfile
import unittest

from tools.csi_indicator_history import audit_archive, merge_observations
from tools.probe_csi_indicator import SOURCE_FIELDS


def artifact(digest, day, values):
    return {"sha256": digest, "observations": [{
        "tradeDate": day,
        "sourceValues": dict(zip(SOURCE_FIELDS, values)),
    }]}


class CsiIndicatorHistoryTests(unittest.TestCase):
    def test_identical_overlap_is_one_daily_observation(self):
        rows = merge_observations([
            artifact("a" * 64, "2026-09-01", [10.0, 11.0, 2.0, 3.0]),
            artifact("b" * 64, "2026-09-01", [10.0, 11.0, 2.0, 3.0]),
        ])
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["status"], "candidate_only")
        self.assertEqual(len(rows[0]["variants"]["pe_total_shares"][0]["artifactSha256s"]), 2)

    def test_revision_nulls_only_conflicting_field_and_retains_variants(self):
        rows = merge_observations([
            artifact("a" * 64, "2026-09-01", [10.0, 11.0, 2.0, 3.0]),
            artifact("b" * 64, "2026-09-01", [12.0, 11.0, 2.0, 3.0]),
        ])
        row = rows[0]
        self.assertEqual(row["status"], "source_revision_conflict")
        self.assertEqual(row["conflictingFields"], ["pe_total_shares"])
        self.assertIsNone(row["sourceValues"]["pe_total_shares"])
        self.assertEqual(row["sourceValues"]["pe_index_shares"], 11.0)
        self.assertEqual(len(row["variants"]["pe_total_shares"]), 2)

    def test_dates_are_sorted_without_interpolation(self):
        rows = merge_observations([
            artifact("a" * 64, "2026-09-01", [10.0, 11.0, 2.0, 3.0]),
            artifact("b" * 64, "2026-08-28", [9.0, 10.0, 1.0, 2.0]),
        ])
        self.assertEqual([row["tradeDate"] for row in rows], ["2026-08-28", "2026-09-01"])

    def test_requested_identity_does_not_include_unrelated_ambiguity(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            archive = root / "archive"
            archive.mkdir()
            (archive / "000933").mkdir()
            routes = root / "routes.json"
            routes.write_text(json.dumps({"routes": [
                {"canonical_code": "000933.CSI"},
                {"canonical_code": "000933.SH"},
            ]}), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "identity_unavailable"):
                audit_archive(
                    archive, routes, date(2026, 9, 2),
                    requested_code="000300.CSI",
                )


if __name__ == "__main__":
    unittest.main()
