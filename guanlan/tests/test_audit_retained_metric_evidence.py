from __future__ import annotations

import json
import sqlite3
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "tools") not in sys.path:
    sys.path.insert(0, str(ROOT / "tools"))

import audit_retained_metric_evidence as retained_audit


class RetainedMetricEvidenceAuditTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        root = Path(self.temporary.name)
        self.database = root / "coverage.db"
        self.catalog = root / "catalog.json"
        self.catalog.write_text(json.dumps({
            "schema": "guanlan.desktop-catalog-snapshot.v1",
            "catalog": [
                {"canonicalId": "000300", "displayName": "沪深300", "category": "宽基指数", "monitoringState": "monitoring", "valuationState": "restricted", "sourceState": "local", "reasonCode": "test"},
                {"canonicalId": "000905", "displayName": "中证500", "category": "宽基指数", "monitoringState": "monitoring", "valuationState": "restricted", "sourceState": "local", "reasonCode": "test"},
            ],
        }), encoding="utf-8")
        self.connection = sqlite3.connect(self.database)
        self.connection.execute("CREATE TABLE index_metrics_daily (code TEXT, trade_date TEXT, metric TEXT, value REAL, unit TEXT, basis TEXT, variant TEXT, source TEXT, fetched_at TEXT, quality_status TEXT)")
        self.connection.execute("CREATE TABLE source_receipt (canonical_code TEXT, provider_code TEXT, actual_data_date TEXT, status TEXT, license_status TEXT, source_tier TEXT, response_digest TEXT, returned_fields TEXT)")

    def tearDown(self) -> None:
        self.connection.close()
        self.temporary.cleanup()

    def _insert_metric(self, code: str, metric: str, unit: str = "x", variant: str = "PR") -> None:
        self.connection.execute(
            "INSERT INTO index_metrics_daily VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (code, "20260814", metric, 12.0, unit, "ttm", variant, "controlled-source", "2026-08-14T17:00:00Z", "accepted"),
        )
        self.connection.commit()

    def test_reports_legacy_coverage_without_values_or_promotion(self) -> None:
        self._insert_metric("000300.CSI", "PE")
        report = retained_audit.audit(self.database, self.catalog, datetime(2026, 8, 16, tzinfo=timezone.utc))
        self.assertEqual(report["formalValuationState"], "restricted")
        self.assertEqual(report["entryCount"], 1)
        entry = report["entries"][0]
        self.assertEqual(entry["canonicalId"], "000300")
        self.assertEqual(entry["fieldName"], "PE")
        self.assertFalse(entry["definitionEvidenceEligible"])
        self.assertIn("per_row_receipt_digest_not_available", entry["blockingGates"])
        self.assertNotIn("12.0", json.dumps(report))

    def test_refuses_to_merge_multiple_provider_codes_for_one_identity(self) -> None:
        self._insert_metric("000300.CSI", "PE")
        self._insert_metric("000300", "PB")
        report = retained_audit.audit(self.database, self.catalog, datetime(2026, 8, 16, tzinfo=timezone.utc))
        self.assertEqual(report["entries"], [])

    def test_marks_unmapped_units_and_unverified_variants_as_blocking(self) -> None:
        self._insert_metric("000905.CSI", "PB", unit="倍", variant="unknown")
        report = retained_audit.audit(self.database, self.catalog, datetime(2026, 8, 16, tzinfo=timezone.utc))
        gates = report["entries"][0]["blockingGates"]
        self.assertIn("unit_not_mapped_to_controlled_definition", gates)
        self.assertIn("price_variant_not_verified", gates)

    def test_never_audits_permanently_rejected_identity(self) -> None:
        self._insert_metric("930903.CSI", "PE")
        report = retained_audit.audit(self.database, self.catalog, datetime(2026, 8, 16, tzinfo=timezone.utc))
        self.assertEqual(report["entries"], [])

    def test_new_receipt_rows_do_not_extend_retained_history(self) -> None:
        self._insert_metric('000300.CSI', 'PB')
        self.connection.execute('ALTER TABLE index_metrics_daily ADD COLUMN receipt_digest TEXT')
        self.connection.execute("""INSERT INTO index_metrics_daily
            (code,trade_date,metric,value,unit,basis,variant,source,fetched_at,quality_status,receipt_digest)
            VALUES('000300.CSI','20260828','PB',1.4,'ratio_x','source_defined_monitoring','PR',
                   'new-source','2026-08-28','accepted','bound-receipt')""")
        self.connection.commit()
        report = retained_audit.audit(self.database, self.catalog)
        entry = report['entries'][0]
        self.assertEqual(entry['recordCount'], 1)
        self.assertEqual(entry['endDate'], '20260814')
        self.assertEqual(entry['definitionShape'], 'stable')
        self.assertFalse(entry['definitionEvidenceEligible'])

    def test_receipt_only_group_is_not_retained_coverage(self) -> None:
        self._insert_metric('000300.CSI', 'PB')
        self.connection.execute('ALTER TABLE index_metrics_daily ADD COLUMN receipt_digest TEXT')
        self.connection.execute("UPDATE index_metrics_daily SET receipt_digest='bound-receipt'")
        self.connection.commit()
        self.assertEqual(retained_audit.audit(self.database, self.catalog)['entries'], [])

    def test_desktop_export_is_hash_anchored_and_stays_restricted(self) -> None:
        self._insert_metric("000300.CSI", "PE")
        configuration = Path(self.temporary.name) / "Configuration"
        report = retained_audit.export_desktop_snapshot(
            self.database,
            self.catalog,
            configuration,
            datetime(2026, 8, 16, tzinfo=timezone.utc),
        )
        snapshot = configuration / "retained_metric_audit" / retained_audit.SNAPSHOT_FILE
        manifest = json.loads((configuration / "retained_metric_audit" / retained_audit.MANIFEST_FILE).read_text(encoding="utf-8"))
        anchor = json.loads((configuration / retained_audit.ANCHOR_FILE).read_text(encoding="utf-8"))
        self.assertTrue(snapshot.is_file())
        self.assertEqual(report["formalValuationState"], "restricted")
        self.assertEqual(manifest["snapshotSha256"], retained_audit._sha256(snapshot.read_bytes()))
        self.assertEqual(anchor["manifestSha256"], retained_audit._sha256((configuration / "retained_metric_audit" / retained_audit.MANIFEST_FILE).read_bytes()))


if __name__ == "__main__":
    unittest.main()
