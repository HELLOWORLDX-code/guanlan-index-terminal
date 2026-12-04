import copy
from datetime import date
import unittest
from tools.probe_csi300_indicator import HEADERS, validate

class IndicatorCandidateTests(unittest.TestCase):
    def setUp(self):
        self.records = [['20260828','000300','沪深300指数','沪深300','CSI 300 Index','CSI 300',10.,11.,2.,3.],
                        ['20260827','000300','沪深300指数','沪深300','CSI 300 Index','CSI 300',10.,11.,2.,3.]]
    def run_check(self, rows=None, headers=None):
        return validate(headers if headers is not None else HEADERS,
                        rows if rows is not None else self.records, date(2026,8,31))
    def test_candidate_never_admitted(self):
        result=self.run_check()
        self.assertEqual(result['recordCount'],2)
        self.assertFalse(result['valuationEnabled'])
        self.assertFalse(result['psAvailable'])
        self.assertEqual(len(result['sourceFields']),4)
    def test_changed_header(self):
        with self.assertRaises(ValueError): self.run_check(headers=HEADERS[::-1])
    def test_duplicate_and_order(self):
        for rows in ([self.records[0]]*2,self.records[::-1],[]):
            with self.assertRaises(ValueError): self.run_check(rows)
    def test_identity_date_values(self):
        for column,value in [(1,'000905'),(0,'20260901'),(0,'20260230'),(6,float('nan')),
                             (7,float('inf')),(8,-1),(9,None),(9,True)]:
            rows=copy.deepcopy(self.records); rows[0][column]=value
            with self.assertRaises((ValueError,TypeError)): self.run_check(rows)

if __name__ == '__main__': unittest.main()
