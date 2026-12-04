import json
import sqlite3
import unittest

from tests.test_import_metric_candidate_file import fixture
from tools.admit_metric_file_candidate import (
    MetricAdmissionError, SCHEMA, admit, validate_review,
)
from tools.import_metric_candidate_file import save, validate


class MetricFileAdmissionTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.db.execute("PRAGMA foreign_keys=ON")
        self.db.execute("CREATE TABLE index_daily(code TEXT,trade_date TEXT)")
        self.db.executemany(
            "INSERT INTO index_daily VALUES('000300.CSI',?)",
            (("20260828",), ("20260831",)),
        )
        rows = [
            {"index_code": "000300.CSI", "trade_date": "20260828", "pe_ttm": "-2.5", "pe_lyr": "", "pb": "1.4", "ps_ttm": "", "dividend_yield": "0", "data_status": "normal", "missing_reason": ""},
            {"index_code": "000300.CSI", "trade_date": "20260831", "pe_ttm": "", "pe_lyr": "", "pb": "", "ps_ttm": "", "dividend_yield": "", "data_status": "missing", "missing_reason": "provider_not_published"},
        ]
        csv_raw, manifest_raw = fixture(rows, pit_eligible=True)
        self.payload = validate(csv_raw, manifest_raw)
        save(self.db, self.payload, "2026-09-02T00:00:00+00:00")

    def review(self, **changes):
        body = {
            "schema": SCHEMA,
            "snapshot_digest": self.payload["snapshot_digest"],
            "index_code": "000300.CSI",
            "review_evidence_id": "independent-review-001",
            "reviewed_by": "independent-reviewer",
            "reviewed_at": "2026-09-02T01:00:00+08:00",
            "source_license_evidence_id": "fixture-evidence",
            "definition_id": "fixture-definition-v1",
            "source_license_accepted": True,
            "definition_accepted": True,
            "pit_accepted": True,
            "model_accepted": True,
            "formal_valuation": False,
        }
        body.update(changes)
        return validate_review(json.dumps(body).encode())

    def test_exact_independent_review_materializes_all_daily_fields(self):
        result = admit(self.db, self.payload["snapshot_digest"], self.review())
        self.assertEqual(result["status"], "admitted_research_only")
        self.assertEqual(result["daily_metric_rows"], 10)
        rows = self.db.execute(
            "SELECT trade_date,metric,value,data_status,missing_reason,pit_eligible "
            "FROM metric_file_admitted_daily ORDER BY trade_date,metric"
        ).fetchall()
        self.assertEqual(len(rows), 10)
        negative = next(row for row in rows if row[0] == "20260828" and row[1] == "pe_ttm")
        self.assertEqual(negative[2], -2.5)
        self.assertEqual(negative[5], 1)
        missing = [row for row in rows if row[0] == "20260831"]
        self.assertTrue(all(row[2] is None and row[3] == "missing" for row in missing))
        self.assertTrue(all(row[4] == "provider_not_published" for row in missing))
        self.assertEqual(self.db.execute("SELECT formal_valuation FROM metric_file_admission").fetchone()[0], 0)

    def test_same_review_is_idempotent(self):
        review = self.review()
        first = admit(self.db, self.payload["snapshot_digest"], review)
        second = admit(self.db, self.payload["snapshot_digest"], review)
        self.assertEqual(second["status"], "already_admitted")
        self.assertEqual(first["admission_digest"], second["admission_digest"])
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM metric_file_admission").fetchone()[0], 1)
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM metric_file_admitted_daily").fetchone()[0], 10)

    def test_rejects_license_definition_identity_and_snapshot_mismatch(self):
        cases = (
            ({"source_license_evidence_id": "other"}, "source_license_evidence_mismatch"),
            ({"definition_id": "other"}, "metric_definition_mismatch"),
            ({"index_code": "000905.CSI"}, "review_identity_mismatch"),
            ({"snapshot_digest": "0" * 64}, "review_snapshot_mismatch"),
        )
        for changes, reason in cases:
            with self.subTest(reason=reason):
                with self.assertRaisesRegex(MetricAdmissionError, reason):
                    admit(self.db, self.payload["snapshot_digest"], self.review(**changes))

    def test_rejects_unaccepted_gates_and_formal_promotion(self):
        for changes, reason in (
            ({"source_license_accepted": False}, "source_license_not_accepted"),
            ({"definition_accepted": False}, "metric_definition_not_accepted"),
            ({"model_accepted": False}, "model_review_not_accepted"),
        ):
            with self.subTest(reason=reason):
                raw = {**self.review(), **changes}
                with self.assertRaisesRegex(MetricAdmissionError, reason):
                    validate_review(json.dumps(raw).encode())
        raw = {**self.review(), "formal_valuation": True}
        with self.assertRaisesRegex(MetricAdmissionError, "review_manifest_invalid"):
            validate_review(json.dumps(raw).encode())

    def test_pit_cannot_exceed_candidate_evidence(self):
        rows = [
            {"index_code": "000300.CSI", "trade_date": "20260828", "pe_ttm": "12", "pe_lyr": "", "pb": "1.4", "ps_ttm": "", "dividend_yield": "", "data_status": "normal", "missing_reason": ""},
            {"index_code": "000300.CSI", "trade_date": "20260831", "pe_ttm": "13", "pe_lyr": "", "pb": "1.5", "ps_ttm": "", "dividend_yield": "", "data_status": "normal", "missing_reason": ""},
        ]
        csv_raw, manifest_raw = fixture(rows, pit_eligible=False)
        payload = validate(csv_raw, manifest_raw)
        save(self.db, payload)
        review = self.review(snapshot_digest=payload["snapshot_digest"], pit_accepted=True)
        with self.assertRaisesRegex(MetricAdmissionError, "pit_evidence_not_candidate_eligible"):
            admit(self.db, payload["snapshot_digest"], review)

    def test_candidate_tamper_is_rechecked_at_admission(self):
        body = json.loads(self.db.execute(
            "SELECT payload FROM metric_file_candidate_snapshot"
        ).fetchone()[0])
        body["rows"][0]["pb"] = 99
        self.db.execute(
            "UPDATE metric_file_candidate_snapshot SET payload=?",
            (json.dumps(body, ensure_ascii=False, sort_keys=True, separators=(",", ":")),),
        )
        with self.assertRaisesRegex(MetricAdmissionError, "candidate_digest_mismatch"):
            admit(self.db, self.payload["snapshot_digest"], self.review())


if __name__ == "__main__":
    unittest.main()
