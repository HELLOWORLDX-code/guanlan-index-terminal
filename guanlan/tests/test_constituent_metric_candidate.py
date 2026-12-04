import json
import sys
import unittest
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from tools.build_constituent_metric_candidate import aggregate,select_latest_weight_snapshot,WEIGHT_FIELDS,DAILY_FIELDS


def response(fields,rows):
    return json.dumps({'code':0,'data':{'fields':list(fields),'items':rows}}).encode()


class ConstituentMetricCandidateTests(unittest.TestCase):
    def test_total_market_value_formulas_and_restriction(self):
        weights=response(WEIGHT_FIELDS,[['000300.SH','A','20260831',60],['000300.SH','B','20260831',40]])
        daily=response(DAILY_FIELDS,[['A','20260831',10,2,4,3,600],['B','20260831',20,1,2,None,400]])
        result=aggregate(weights,daily,{'pe_ttm':12.5,'pb':10/7})
        self.assertAlmostEqual(result['candidateMetrics']['pe_ttm'],12.5)
        self.assertAlmostEqual(result['candidateMetrics']['pb'],10/7)
        self.assertAlmostEqual(result['candidateMetrics']['ps_ttm'],20/7)
        self.assertEqual(result['candidateMetrics']['dividend_yield_ttm'],3)
        self.assertEqual(result['marketValueCoveragePercent']['dividend_yield_ttm'],60)
        self.assertEqual(result['formalValuation'],'disabled')
        self.assertFalse(result['databaseWrite'])
        self.assertEqual(result['membershipCarryForwardDays'],0)

    def test_recent_prior_weight_snapshot_is_allowed_without_future_leakage(self):
        weights=response(WEIGHT_FIELDS,[['000300.SH','A','20260828',100]])
        daily=response(DAILY_FIELDS,[['A','20260901',10,2,4,3,600]])
        result=aggregate(weights,daily,{'pe_ttm':10,'pb':2})
        self.assertEqual(result['tradeDate'],'20260901')
        self.assertEqual(result['weightTradeDate'],'20260828')
        self.assertEqual(result['membershipCarryForwardDays'],4)

    def test_latest_nonfuture_weight_snapshot_is_selected(self):
        weights=response(WEIGHT_FIELDS,[
            ['000300.SH','A','20260801',100],
            ['000300.SH','A','20260828',60],
            ['000300.SH','B','20260828',40],
            ['000300.SH','A','20260902',100],
        ])
        selected=select_latest_weight_snapshot(weights,'20260901')
        body=json.loads(selected)
        self.assertEqual(len(body['data']['items']),2)
        self.assertEqual({row[2] for row in body['data']['items']},{'20260828'})

    def test_date_mismatch_and_missing_member_fail_closed(self):
        weights=response(WEIGHT_FIELDS,[['000300.SH','A','20260902',100]])
        with self.assertRaisesRegex(ValueError,'date_mismatch'):
            aggregate(weights,response(DAILY_FIELDS,[['A','20260901',10,2,4,3,600]]),{'pe_ttm':10,'pb':2})
        weights=response(WEIGHT_FIELDS,[['000300.SH','A','20260727',100]])
        with self.assertRaisesRegex(ValueError,'date_mismatch'):
            aggregate(weights,response(DAILY_FIELDS,[['A','20260901',10,2,4,3,600]]),{'pe_ttm':10,'pb':2})
        weights=response(WEIGHT_FIELDS,[['000300.SH','A','20260831',100]])
        with self.assertRaisesRegex(ValueError,'row_missing'):
            aggregate(weights,response(DAILY_FIELDS,[['B','20260831',10,2,4,3,600]]),{'pe_ttm':10,'pb':2})


if __name__=='__main__': unittest.main()
