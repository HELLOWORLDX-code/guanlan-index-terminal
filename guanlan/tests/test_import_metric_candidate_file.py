import csv
import hashlib
import io
import json
import sqlite3
import unittest

from tools.import_metric_candidate_file import (
    CandidateImportError, CSV_COLUMNS, SCHEMA, UNITS, save, validate,
)


def fixture(rows, **changes):
    stream = io.StringIO(newline="")
    writer = csv.DictWriter(stream, fieldnames=CSV_COLUMNS, lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    raw = stream.getvalue().encode()
    manifest = {
        "schema": SCHEMA,
        "index_code": "000300.CSI",
        "data_source": "reviewed-local-file",
        "license_evidence_id": "fixture-evidence",
        "definition_id": "fixture-definition-v1",
        "variant": "PR",
        "units": UNITS,
        "csv_sha256": hashlib.sha256(raw).hexdigest(),
        "pit_eligible": False,
        "coverage_complete": True,
        "formal_valuation": False,
    }
    manifest.update(changes)
    return raw, json.dumps(manifest, ensure_ascii=False, sort_keys=True).encode()


class MetricCandidateFileImportTests(unittest.TestCase):
    def rows(self):
        return [
            {"index_code": "000300.CSI", "trade_date": "20260828", "pe_ttm": "-2.5", "pe_lyr": "", "pb": "1.4", "ps_ttm": "", "dividend_yield": "0", "data_status": "normal", "missing_reason": ""},
            {"index_code": "000300.CSI", "trade_date": "20260831", "pe_ttm": "13.8", "pe_lyr": "14.2", "pb": "1.5", "ps_ttm": "1.8", "dividend_yield": "2.6", "data_status": "normal", "missing_reason": ""},
        ]

    def db(self):
        db = sqlite3.connect(":memory:")
        db.execute("CREATE TABLE index_daily(code TEXT, trade_date TEXT)")
        db.executemany(
            "INSERT INTO index_daily VALUES(?,?)",
            (("000300.CSI", "20260828"), ("000300.CSI", "20260831")),
        )
        return db

    def test_valid_daily_candidate_preserves_missing_zero_yield_and_negative_pe(self):
        raw, manifest = fixture(self.rows())
        payload = validate(raw, manifest)
        self.assertEqual(len(payload["rows"]), 2)
        self.assertEqual(payload["rows"][0]["pe_ttm"], -2.5)
        self.assertIsNone(payload["rows"][0]["ps_ttm"])
        self.assertEqual(payload["rows"][0]["dividend_yield"], 0.0)
        self.assertFalse(payload["formal_valuation"])

    def test_save_is_append_only_and_idempotent(self):
        raw, manifest = fixture(self.rows())
        payload = validate(raw, manifest)
        db = self.db()
        self.assertEqual(save(db, payload, "2026-09-02T00:00:00Z"), "imported_candidate")
        self.assertEqual(save(db, payload, "2026-09-02T00:00:01Z"), "already_present")
        self.assertEqual(db.execute("SELECT COUNT(*) FROM metric_file_candidate_snapshot").fetchone()[0], 1)

    def test_rejects_digest_mismatch_and_formal_promotion(self):
        raw, manifest = fixture(self.rows(), csv_sha256="0" * 64)
        with self.assertRaisesRegex(CandidateImportError, "csv_digest_mismatch"):
            validate(raw, manifest)
        raw, manifest = fixture(self.rows(), formal_valuation=True)
        with self.assertRaisesRegex(CandidateImportError, "formal_valuation_forbidden"):
            validate(raw, manifest)

    def test_rejects_duplicate_unsorted_dates_and_identity_mismatch(self):
        rows = self.rows()
        rows[1]["trade_date"] = rows[0]["trade_date"]
        raw, manifest = fixture(rows)
        with self.assertRaisesRegex(CandidateImportError, "trade_dates_not_strictly_increasing"):
            validate(raw, manifest)
        rows = self.rows()
        rows[1]["index_code"] = "000905.CSI"
        raw, manifest = fixture(rows)
        with self.assertRaisesRegex(CandidateImportError, "index_identity_mismatch"):
            validate(raw, manifest)

    def test_rejects_nonfinite_placeholder_zero_and_invalid_missing_row(self):
        for field, value, reason in (
            ("pb", "NaN", "pb_invalid"),
            ("ps_ttm", "0", "ps_ttm_non_positive"),
            ("pe_ttm", "0", "pe_ttm_zero_placeholder"),
        ):
            rows = self.rows()
            rows[0][field] = value
            raw, manifest = fixture(rows)
            with self.assertRaisesRegex(CandidateImportError, reason):
                validate(raw, manifest)
        rows = self.rows()
        for field in ("pe_ttm", "pe_lyr", "pb", "ps_ttm", "dividend_yield"):
            rows[0][field] = ""
        raw, manifest = fixture(rows)
        with self.assertRaisesRegex(CandidateImportError, "normal_metric_row_empty"):
            validate(raw, manifest)

    def test_explicit_missing_trading_day_is_preserved_without_fake_zero(self):
        rows = self.rows()
        for field in ("pe_ttm", "pe_lyr", "pb", "ps_ttm", "dividend_yield"):
            rows[0][field] = ""
        rows[0]["data_status"] = "missing"
        rows[0]["missing_reason"] = "provider_not_published"
        raw, manifest = fixture(rows)
        payload = validate(raw, manifest)
        self.assertEqual(payload["rows"][0]["data_status"], "missing")
        self.assertIsNone(payload["rows"][0]["pe_ttm"])
        self.assertEqual(payload["rows"][0]["missing_reason"], "provider_not_published")
        self.assertEqual(save(self.db(), payload), "imported_candidate")

    def test_save_rejects_weekend_and_incomplete_full_coverage(self):
        rows = self.rows()
        rows[1]["trade_date"] = "20260829"
        raw, manifest = fixture(rows)
        payload = validate(raw, manifest)
        with self.assertRaisesRegex(CandidateImportError, "candidate_contains_non_trading_date"):
            save(self.db(), payload)
        incomplete_rows = self.rows()
        incomplete_rows[1]["trade_date"] = "20260901"
        raw, manifest = fixture(incomplete_rows)
        payload = validate(raw, manifest)
        db = self.db()
        db.execute("INSERT INTO index_daily VALUES('000300.CSI','20260901')")
        with self.assertRaisesRegex(CandidateImportError, "trading_day_coverage_incomplete"):
            save(db, payload)

    def test_rejects_wrong_units_prohibited_identity_and_invalid_date(self):
        raw, manifest = fixture(self.rows(), units={**UNITS, "pb": "percent"})
        with self.assertRaisesRegex(CandidateImportError, "metric_units_invalid"):
            validate(raw, manifest)
        rows = self.rows()
        for row in rows:
            row["index_code"] = "930903.CSI"
        raw, manifest = fixture(rows, index_code="930903.CSI")
        with self.assertRaisesRegex(CandidateImportError, "index_identity_invalid"):
            validate(raw, manifest)
        rows = self.rows()
        rows[0]["trade_date"] = "20260230"
        raw, manifest = fixture(rows)
        with self.assertRaisesRegex(CandidateImportError, "trade_date_invalid"):
            validate(raw, manifest)


if __name__ == "__main__":
    unittest.main()
