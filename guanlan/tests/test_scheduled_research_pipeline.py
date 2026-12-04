import json
import io
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tools import run_scheduled_research_pipeline as pipeline
from tools.run_scheduled_research_pipeline import accepted_batch_metrics, refresh_candidate, run
from tools.collect_local_research_candidates import API_FIELDS


def response(api, rows):
    return json.dumps({"code": 0, "data": {"fields": list(API_FIELDS[api]), "items": rows}}).encode()


class ScheduledResearchPipelineTests(unittest.TestCase):
    def _db(self, path: Path):
        c = sqlite3.connect(path)
        c.executescript("""CREATE TABLE daily_update_batches(batch_id TEXT,target_trade_date TEXT,status TEXT);
        CREATE TABLE index_metrics_daily(code TEXT,trade_date TEXT,metric TEXT,value REAL,quality_status TEXT,actual_data_date TEXT,target_trade_date TEXT);""")
        c.execute("INSERT INTO daily_update_batches VALUES('B','20260831','success')")
        c.executemany("INSERT INTO index_metrics_daily VALUES(?,?,?,?,?,?,?)", [
            ('000300.CSI','20260831','PE_TTM',14.0,'accepted','20260831','20260831'),
            ('000300.CSI','20260831','PB',1.4,'accepted','20260831','20260831')])
        c.commit(); c.close()

    def test_same_day_metrics_and_candidate_refresh(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary); db = root / 'r.db'; self._db(db)
            self.assertEqual(accepted_batch_metrics(db, 'B'), ('20260831', {'pe_ttm': 14.0, 'pb': 1.4}))
            weights = [["000300.SH", "A", "20260831", 60], ["000300.SH", "B", "20260831", 40]]
            daily = [["A", "20260831", 10, 2, 4, 3, 600], ["B", "20260831", 20, 1, 2, 2, 400]]
            def dc(target, output):
                raw=response('daily_basic',daily); name='d.json'; (output/name).write_bytes(raw)
                return {'artifacts':[{'file':name,'sha256':__import__('hashlib').sha256(raw).hexdigest().upper(),
                                      'fetchedAt':'2026-08-31T08:10:00+00:00'}],
                        'collectedAt':'2026-08-31T08:10:00+00:00'}
            def wc(code,target,output):
                raw=response('index_weight',weights); name='w.json'; (output/name).write_bytes(raw)
                return {'artifacts':[{'file':name,'sha256':__import__('hashlib').sha256(raw).hexdigest().upper(),
                                      'fetchedAt':'2026-08-31T08:10:01+00:00'}],
                        'collectedAt':'2026-08-31T08:10:01+00:00'}
            result=refresh_candidate('20260831',{'pe_ttm':14,'pb':1.4},root,dc,wc)
            self.assertEqual(result['status'],'candidate_refreshed')
            payload=json.loads((root/result['artifact']).read_text(encoding='utf-8'))
            self.assertEqual(payload['schema'],'guanlan.scheduled-current-valuation-candidate.v2')
            self.assertTrue(payload['availabilityEvidence']['prospectiveCollection'])
            self.assertEqual(payload['sourceArtifacts']['dailyBasic']['file'],'d.json')
            self.assertAlmostEqual(payload['metrics']['roe_ttm_derived']['value'],10)
            self.assertFalse(payload['desktopPublish'])

    def test_monitoring_failure_or_missing_metrics_fails_closed(self):
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary); db=root/'r.db'; self._db(db)
            failed=run(db,root,lambda:{'status':'partial','fail_count':1},lambda *_: self.fail())
            self.assertEqual(failed['current_valuation_candidate']['status'],'not_eligible')
            missing=run(db,root,lambda:{'status':'success','fail_count':0,'batch_id':'B','basic_metrics_completed_codes':[]},lambda *_: self.fail())
            self.assertEqual(missing['current_valuation_candidate']['error_code'],'same_day_basic_metrics_incomplete')

    def test_full_run_binds_batch_date(self):
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary); db=root/'r.db'; self._db(db); seen=[]
            outcome=run(db,root,lambda:{'status':'success','fail_count':0,'batch_id':'B','basic_metrics_completed_codes':['000300.CSI']},
                lambda target,official,output:(seen.append((target,official,output)) or {'status':'candidate_refreshed'}))
            self.assertEqual(seen,[('20260831',{'pe_ttm':14.0,'pb':1.4},root)])
            self.assertEqual(outcome['target_trade_date'],'20260831')
            self.assertEqual(outcome['current_valuation_candidate']['status'],'candidate_refreshed')

    def test_unexpected_headless_failure_still_records_bounded_receipt(self):
        with patch.object(pipeline, "run", side_effect=RuntimeError("provider-secret-must-not-escape")), patch.object(
            pipeline, "record_result"
        ) as receipt, patch.object(pipeline, "synchronize_runtime_history", return_value=False) as synchronize, patch("sys.stdout", new=None):
            self.assertEqual(pipeline.main(["--execute", "--acknowledge-monitoring-only"]), 1)
        synchronize.assert_called_once()
        recorded = receipt.call_args.args[1]
        self.assertEqual(recorded["status"], "failed")
        self.assertEqual(recorded["error_code"], "scheduled_pipeline_exception")
        self.assertNotIn("provider-secret", json.dumps(recorded))


if __name__=='__main__': unittest.main()
