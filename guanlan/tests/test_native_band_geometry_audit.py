import copy
import unittest
from tools.verify_native_band_geometry import verify


class NativeBandAuditTests(unittest.TestCase):
    def setUp(self):
        self.response = {'items':[
            {'tradeDate':d,'bands':dict(zip(('q10','q30','q50','q70','q90'),(10,20,30,40,50)))}
            for d in ('2024-01-02','2024-01-03','2024-01-05','2024-01-08')],
            'dataCompleteness':{'calendarStatus':'normal','historicalMissingDates':['2024-01-04'],
                                'pendingCurrentDates':[]}}
        self.native = {'dates':[r['tradeDate'] for r in self.response['items']],
            'boundaries':[[10,20,30,40,50] for _ in range(4)],'breaks':[2],'runs':[[0,1],[2,3]]}

    def test_real_daily_edges_and_calendar_gap(self):
        self.assertEqual(verify(self.response,self.native)['edges'],2)

    def test_pending_publication_date_is_not_a_chart_break(self):
        self.response['dataCompleteness']['historicalMissingDates'] = []
        self.response['dataCompleteness']['pendingCurrentDates'] = ['2024-01-04']
        self.native['breaks'] = []
        self.native['runs'] = [[0,1,2,3]]
        self.assertEqual(verify(self.response,self.native)['edges'],3)

    def test_mutations_rejected(self):
        for field,value in [('dates',['2024-01-02']),('boundaries',[[0]*5]*4),
                ('breaks',[]),('runs',[[0,1,2,3]]),('runs',[[0,1]]),('runs',[[0,1],[2,2,3]])]:
            with self.subTest(field=field,value=value):
                bad=copy.deepcopy(self.native)
                bad[field]=value
                with self.assertRaises(AssertionError): verify(self.response,bad)

    def test_missing_boundary_keeps_other_data_but_removes_area(self):
        del self.response['items'][1]['bands']['q50']
        self.native['boundaries'][1]=[None]*5
        self.native['runs']=[[2,3]]
        self.assertEqual(verify(self.response,self.native)['validBandDays'],3)

    def test_null_bands(self):
        for row in self.response['items']: row['bands']=None
        self.native['boundaries']=[[None]*5 for _ in range(4)]
        self.native['runs']=[]
        self.assertEqual(verify(self.response,self.native)['edges'],0)
