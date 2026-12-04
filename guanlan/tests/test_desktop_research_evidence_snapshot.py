from __future__ import annotations

import sqlite3
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from desktop_research_evidence_snapshot import _build_payload, _has_verified_coverage


class DesktopResearchEvidenceSnapshotTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.db = Path(self.temporary.name) / "research.db"
        self.connection = sqlite3.connect(self.db)
        self.connection.execute("CREATE TABLE product_mapping (code TEXT, fund_code TEXT, fund_name TEXT, channel TEXT, fee_note TEXT, scale TEXT, scale_value REAL, scale_unit TEXT, scale_as_of_date TEXT, tracking_method TEXT, inception_date TEXT, evidence_date TEXT, source TEXT, status TEXT)")
        self.connection.execute("CREATE TABLE constituent_snapshot (code TEXT, trade_date TEXT, stock_code TEXT, stock_name TEXT, weight REAL, industry TEXT, source TEXT)")
        self.mapping = {"000300.CSI": "000300"}
        self.now = datetime(2026, 8, 16, 12, tzinfo=timezone.utc)

    def tearDown(self) -> None:
        self.connection.close()
        self.temporary.cleanup()

    def test_complete_evidence_projects_counts_without_sensitive_rows(self) -> None:
        self.connection.executemany(
            "INSERT INTO product_mapping VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [
                ("000300.CSI", "510300", "ETF A", "etf", "0.15%", "100.0 net_assets_cny_million", 100.0, "net_assets_cny_million", "20260814", "完全复制", "20120528", "20260814", "exchange", "representative_verified"),
                ("000300.CSI", "123456", "Fund A", "off_exchange_index", "0.12%", "800000.0 fund_shares_10k", 800000.0, "fund_shares_10k", "20260814", "完全复制", "20111115", "20260814", "fund_company", "representative_verified"),
            ],
        )
        self.connection.executemany(
            "INSERT INTO constituent_snapshot VALUES (?, ?, ?, ?, ?, ?, ?)",
            [
                ("000300.CSI", "20260814", "600000", "A", 50.0, "金融", "official"),
                ("000300.CSI", "20260814", "600001", "B", 50.0, "科技", "official"),
            ],
        )
        payload = _build_payload(self.connection, self.mapping, self.now)
        self.assertEqual(payload["products"], [{"canonicalId": "000300", "asOfDate": "20260814", "evidenceState": "verified", "etfCount": 1, "offExchangeFundCount": 1}])
        self.assertEqual(payload["constituents"], [{"canonicalId": "000300", "asOfDate": "20260814", "evidenceState": "verified", "constituentCount": 2, "industryCount": 2}])
        self.assertEqual(payload["constituentSearch"], [
            {"canonicalId": "000300", "asOfDate": "20260814", "stockCode": "600000", "stockName": "A", "industry": "金融"},
            {"canonicalId": "000300", "asOfDate": "20260814", "stockCode": "600001", "stockName": "B", "industry": "科技"},
        ])
        self.assertNotIn("fund_name", str(payload))
        self.assertNotIn("source", str(payload["constituentSearch"]))
        self.assertTrue(_has_verified_coverage(payload))

    def test_incomplete_or_untrusted_rows_are_not_projected(self) -> None:
        self.connection.execute("INSERT INTO product_mapping VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", ("000300.CSI", "510300", "ETF A", "etf", "", "100.0 net_assets_cny_million", 100.0, "net_assets_cny_million", "20260814", "完全复制", "20120528", "20260814", "exchange", "representative_verified"))
        self.connection.execute("INSERT INTO constituent_snapshot VALUES (?, ?, ?, ?, ?, ?, ?)", ("000300.CSI", "20260814", "600000", "A", 20.0, "金融", "unverified"))
        payload = _build_payload(self.connection, self.mapping, self.now)
        self.assertEqual(payload["products"], [])
        self.assertEqual(payload["constituents"], [])
        self.assertEqual(payload["constituentSearch"], [])
        self.assertFalse(_has_verified_coverage(payload))

    def test_prohibited_or_future_identity_rows_are_not_projected(self) -> None:
        self.connection.executemany(
            "INSERT INTO product_mapping VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [
                ("930903.CSI", "x", "x", "etf", "x", "1.0 net_assets_cny_million", 1.0, "net_assets_cny_million", "20260814", "完全复制", "20120528", "20260814", "exchange", "representative_verified"),
                ("930903.CSI", "y", "y", "off_exchange_index", "x", "1.0 net_assets_cny_million", 1.0, "net_assets_cny_million", "20260814", "完全复制", "20120528", "20260814", "fund_company", "representative_verified"),
            ],
        )
        self.connection.execute("INSERT INTO constituent_snapshot VALUES (?, ?, ?, ?, ?, ?, ?)", ("000300.CSI", "20990101", "600000", "A", 100.0, "金融", "official"))
        payload = _build_payload(self.connection, self.mapping, self.now)
        self.assertEqual(payload["products"], [])
        self.assertEqual(payload["constituents"], [])
        self.assertEqual(payload["constituentSearch"], [])

    def test_legacy_text_scale_without_auditable_v3_fields_is_not_projected(self) -> None:
        self.connection.executemany(
            "INSERT INTO product_mapping VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [
                ("000300.CSI", "510300", "ETF A", "etf", "0.15%", "100 亿", None, None, None, "完全复制", "20120528", "20260814", "exchange", "representative_verified"),
                ("000300.CSI", "123456", "Fund A", "off_exchange_index", "0.12%", "80 亿", None, None, None, "完全复制", "20111115", "20260814", "fund_company", "representative_verified"),
            ],
        )
        payload = _build_payload(self.connection, self.mapping, self.now)
        self.assertEqual(payload["products"], [])


if __name__ == "__main__":
    unittest.main()
