import sqlite3
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tools.plan_metric_history_coverage import inventory


class InventoryTests(unittest.TestCase):
    def test_read_only_counts_never_imply_admission(self):
        db=sqlite3.connect(':memory:')
        db.executescript('CREATE TABLE index_catalog(code TEXT,name TEXT); CREATE TABLE index_daily(code TEXT,trade_date TEXT); CREATE TABLE index_metrics_daily(code TEXT);')
        db.execute("INSERT INTO index_catalog VALUES('000016.SH','上证50')")
        db.execute("INSERT INTO index_daily VALUES('000016.SH','20260828')")
        before=db.total_changes
        result=inventory(db)
        row=next(x for x in result['items'] if x['code']=='000016.SH')
        self.assertEqual(row['retainedPriceCoverage']['rows'],1)
        self.assertEqual(row['retainedMetricRows'],0)
        self.assertTrue(row['historyAdapterAvailable'])
        self.assertFalse(row['historicalMetricRouteAdmitted'])
        self.assertTrue(result['candidateCoverageIsNotAccountEntitlement'])
        self.assertEqual(db.total_changes,before)
        self.assertEqual(next(x for x in result['items'] if x['code']=='000300.CSI')['status'],'existing_route')
        db.close()
