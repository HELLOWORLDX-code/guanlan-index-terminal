from __future__ import annotations

import sqlite3
import sys
import tempfile
import unittest
import hashlib
from datetime import datetime, timezone
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools import import_local_research_evidence as importer
from tools.import_local_research_evidence import apply_plan, validate_document
from tools import refresh_local_research_evidence_snapshot as snapshot_refresher
from desktop_research_evidence_snapshot import _build_payload


class LocalResearchEvidenceImportTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.database = Path(self.temporary.name) / "runtime.db"
        self.evidence_directory = Path(self.temporary.name) / "evidence"
        self.evidence_directory.mkdir()
        source = self.evidence_directory / "official-source.txt"
        source.write_bytes(b"reviewed local source evidence")
        self.evidence_digest = hashlib.sha256(source.read_bytes()).hexdigest().upper()
        self.original_runtime_db = importer.RUNTIME_DB
        importer.RUNTIME_DB = self.database
        self.mapping = {f"TEST{index:03d}.CSI": f"TEST{index:03d}" for index in range(297)}
        self.mapping.update({"000300.CSI": "000300", "000905.CSI": "000905"})

    def tearDown(self) -> None:
        importer.RUNTIME_DB = self.original_runtime_db
        self.temporary.cleanup()

    def _document(self) -> dict[str, object]:
        return {
            "schema": "guanlan.local-research-evidence.v3",
            "evidenceId": "official-index-evidence-20260817",
            "evidenceDate": "20260814",
            "evidenceDigestSha256": self.evidence_digest,
            "sourceFileName": "official-source.txt",
            "products": [
                {"code": "000300.CSI", "fundCode": "510300", "fundName": "ETF", "channel": "etf", "feeNote": "0.15%", "scaleValue": 100.0, "scaleUnit": "net_assets_cny_million", "scaleAsOfDate": "20260814", "trackingMethod": "完全复制", "inceptionDate": "20120528", "source": "exchange"},
                {"code": "000300.CSI", "fundCode": "110020", "fundName": "Index Fund", "channel": "off_exchange_index", "feeNote": "0.12%", "scaleValue": 800000.0, "scaleUnit": "fund_shares_10k", "scaleAsOfDate": "20260814", "trackingMethod": "完全复制", "inceptionDate": "20111115", "source": "fund_company"},
            ],
            "constituents": [
                {"code": "000300.CSI", "tradeDate": "20260814", "stockCode": "600000", "stockName": "A", "weight": 50.0, "industry": "金融", "source": "official"},
                {"code": "000300.CSI", "tradeDate": "20260814", "stockCode": "600001", "stockName": "B", "weight": 50.0, "industry": "科技", "source": "official"},
            ],
        }

    def test_valid_document_creates_an_atomic_append_only_plan(self) -> None:
        plan = validate_document(self._document(), self.mapping, self.evidence_directory)
        result = apply_plan(plan, database=self.database, snapshot_writer=lambda: None)
        self.assertEqual(result["status"], "written")
        self.assertEqual(result["formal_valuation"], "disabled")
        self.assertEqual(result["desktopResearchEvidenceSnapshot"], "written")
        connection = sqlite3.connect(self.database)
        try:
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM product_mapping").fetchone()[0], 2)
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM product_mapping WHERE tracking_method <> '' AND inception_date <> '' AND scale_value > 0 AND scale_unit <> '' AND scale_as_of_date <> ''").fetchone()[0], 2)
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM constituent_snapshot").fetchone()[0], 2)
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM research_evidence_receipt").fetchone()[0], 1)
            payload = _build_payload(connection, {"000300.CSI": "000300"}, datetime(2026, 8, 17, tzinfo=timezone.utc))
            self.assertEqual(payload["products"], [{"canonicalId": "000300", "asOfDate": "20260814", "evidenceState": "verified", "etfCount": 1, "offExchangeFundCount": 1}])
            self.assertEqual(payload["constituents"], [{"canonicalId": "000300", "asOfDate": "20260814", "evidenceState": "verified", "constituentCount": 2, "industryCount": 2}])
            self.assertEqual(payload["constituentSearch"], [
                {"canonicalId": "000300", "asOfDate": "20260814", "stockCode": "600000", "stockName": "A", "industry": "金融"},
                {"canonicalId": "000300", "asOfDate": "20260814", "stockCode": "600001", "stockName": "B", "industry": "科技"},
            ])
            self.assertNotIn("fundName", str(payload))
            self.assertNotIn("source", str(payload["constituentSearch"]))
            self.assertNotIn("weight", str(payload["constituentSearch"]))
        finally:
            connection.close()

    def test_incomplete_product_pair_and_prohibited_identity_fail_before_writing(self) -> None:
        incomplete = self._document()
        incomplete["products"] = incomplete["products"][:1]  # type: ignore[index]
        with self.assertRaisesRegex(ValueError, "product_pair_incomplete"):
            validate_document(incomplete, self.mapping, self.evidence_directory)

        prohibited = self._document()
        prohibited["constituents"][0]["code"] = "930903.CSI"  # type: ignore[index]
        with self.assertRaisesRegex(ValueError, "constituent_identity_invalid"):
            validate_document(prohibited, self.mapping, self.evidence_directory)

    def test_product_without_tracking_method_or_valid_inception_date_is_restricted(self) -> None:
        missing_tracking = self._document()
        del missing_tracking["products"][0]["trackingMethod"]  # type: ignore[index]
        with self.assertRaisesRegex(ValueError, "product_keys_invalid"):
            validate_document(missing_tracking, self.mapping, self.evidence_directory)

        future_inception = self._document()
        future_inception["products"][0]["inceptionDate"] = "20260815"  # type: ignore[index]
        with self.assertRaisesRegex(ValueError, "product_inception_date_invalid"):
            validate_document(future_inception, self.mapping, self.evidence_directory)

        invalid_scale = self._document()
        invalid_scale["products"][0]["scaleUnit"] = "assets"  # type: ignore[index]
        with self.assertRaisesRegex(ValueError, "product_scale_invalid"):
            validate_document(invalid_scale, self.mapping, self.evidence_directory)

    def test_missing_or_tampered_source_artifact_is_rejected_before_writing(self) -> None:
        missing = self._document()
        missing["sourceFileName"] = "missing-source.txt"
        with self.assertRaisesRegex(ValueError, "evidence_artifact_invalid"):
            validate_document(missing, self.mapping, self.evidence_directory)

        source = self.evidence_directory / "official-source.txt"
        source.write_bytes(b"tampered")
        with self.assertRaisesRegex(ValueError, "evidence_artifact_digest_mismatch"):
            validate_document(self._document(), self.mapping, self.evidence_directory)

    def test_duplicate_receipt_rolls_back_all_new_rows(self) -> None:
        plan = validate_document(self._document(), self.mapping, self.evidence_directory)
        apply_plan(plan, database=self.database, snapshot_writer=lambda: None)
        with self.assertRaises(sqlite3.IntegrityError):
            apply_plan(plan, database=self.database, snapshot_writer=lambda: None)
        connection = sqlite3.connect(self.database)
        try:
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM product_mapping").fetchone()[0], 2)
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM constituent_snapshot").fetchone()[0], 2)
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM research_evidence_receipt").fetchone()[0], 1)
        finally:
            connection.close()

    def test_later_product_evidence_is_append_only_and_becomes_the_current_verified_projection(self) -> None:
        first_plan = validate_document(self._document(), self.mapping, self.evidence_directory)
        apply_plan(first_plan, database=self.database, snapshot_writer=lambda: None)

        revised_artifact = self.evidence_directory / "official-source-revised.txt"
        revised_artifact.write_bytes(b"reviewed local source evidence revision")
        revised = self._document()
        revised["evidenceId"] = "official-index-evidence-20260817-r2"
        revised["evidenceDate"] = "20260815"
        revised["sourceFileName"] = revised_artifact.name
        revised["evidenceDigestSha256"] = hashlib.sha256(revised_artifact.read_bytes()).hexdigest().upper()
        for row in revised["constituents"]:  # type: ignore[index]
            row["tradeDate"] = "20260815"

        second_plan = validate_document(revised, self.mapping, self.evidence_directory)
        apply_plan(second_plan, database=self.database, snapshot_writer=lambda: None)
        connection = sqlite3.connect(self.database)
        try:
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM research_evidence_receipt").fetchone()[0], 2)
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM product_mapping_evidence").fetchone()[0], 4)
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM product_mapping").fetchone()[0], 2)
            payload = _build_payload(connection, {"000300.CSI": "000300"}, datetime(2026, 8, 17, tzinfo=timezone.utc))
            self.assertEqual(payload["products"], [{"canonicalId": "000300", "asOfDate": "20260815", "evidenceState": "verified", "etfCount": 1, "offExchangeFundCount": 1}])
        finally:
            connection.close()

    def test_snapshot_failure_never_erases_validly_imported_local_evidence(self) -> None:
        plan = validate_document(self._document(), self.mapping, self.evidence_directory)
        result = apply_plan(
            plan,
            database=self.database,
            snapshot_writer=lambda: (_ for _ in ()).throw(OSError("projection unavailable")),
        )
        self.assertEqual(result["desktopResearchEvidenceSnapshot"], "unavailable")
        connection = sqlite3.connect(self.database)
        try:
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM research_evidence_receipt").fetchone()[0], 1)
        finally:
            connection.close()

    def test_snapshot_recovery_only_rebuilds_the_desktop_projection_contract(self) -> None:
        called = False

        def writer() -> Path:
            nonlocal called
            called = True
            return Path(self.temporary.name) / "research-evidence.envelope.json"

        exit_code, result = snapshot_refresher.refresh_local_projection(writer)
        self.assertTrue(called)
        self.assertEqual(exit_code, 0)
        self.assertEqual(result, {
            "status": "written",
            "monitoring_only": True,
            "formal_valuation": "disabled",
            "desktopResearchEvidenceSnapshot": "written",
        })

        exit_code, result = snapshot_refresher.refresh_local_projection(
            lambda: (_ for _ in ()).throw(OSError("projection unavailable"))
        )
        self.assertEqual(exit_code, 1)
        self.assertEqual(result["status"], "restricted")
        self.assertTrue(result["monitoring_only"])
        self.assertEqual(result["formal_valuation"], "disabled")


if __name__ == "__main__":
    unittest.main()
