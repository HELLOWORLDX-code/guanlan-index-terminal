import unittest
from copy import deepcopy
import math
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from tools.verify_current_bands import verify


class BandVerifierTests(unittest.TestCase):
    def fixture(self):
        # Isolated synthetic fixture, never written to the real market database.
        raw=[{'trade_date':str(i),'pb':2.0,'close_price':100+i,'pit_verified':True} for i in range(60)]
        items=[]
        for r in raw:
            v=r['close_price']
            items.append({'tradeDate':r['trade_date'],'bands':{f'q{q}':v for q in (10,30,50,70,90)},
                          'bandAreas':[{'lower':a,'upper':b} for a,b in [(None,v),(v,v),(v,v),(v,v),(v,None)]]})
        return items,raw

    def test_valid(self):
        items,raw=self.fixture(); self.assertEqual(verify(items,raw,'pb')['formulaChecks'],300)

    def test_bad_formula(self):
        items,raw=self.fixture(); items[1]['bands']['q30']+=1
        with self.assertRaisesRegex(AssertionError,'formula'): verify(items,raw,'pb')

    def test_zero_filled_area(self):
        items,raw=self.fixture(); items[0]['bandAreas'][2]['lower']=0
        with self.assertRaisesRegex(AssertionError,'area_edge'): verify(items,raw,'pb')

    def test_unverified_price(self):
        items,raw=self.fixture(); raw[0]['pit_verified']=False
        with self.assertRaisesRegex(AssertionError,'unverified'): verify(items,raw,'pb')

    def test_dropped_date(self):
        items,raw=self.fixture()
        with self.assertRaisesRegex(AssertionError,'daily_date'): verify(items[1:],raw,'pb')

    def test_visible_window_uses_separate_full_history_reference(self):
        reference=[{'trade_date':str(i),'pb':float(i+1),'close_price':200+i,'pit_verified':True}
                   for i in range(100)]
        raw=reference[40:]
        sample=[r['pb'] for r in reference]
        quantiles=[]
        for q in (10,30,50,70,90):
            h=(len(sample)-1)*q/100; low=math.floor(h)
            quantiles.append(sample[low]+(sample[math.ceil(h)]-sample[low])*(h-low))
        items=[]
        for r in raw:
            bands=[r['close_price']/r['pb']*v for v in quantiles]
            items.append({'tradeDate':r['trade_date'],
                          'bands':{f'q{q}':v for q,v in zip((10,30,50,70,90),bands)},
                          'bandAreas':[{'lower':a,'upper':b} for a,b in [
                              (None,bands[0]),(bands[0],bands[1]),(bands[1],bands[3]),
                              (bands[3],bands[4]),(bands[4],None)]]})
        self.assertEqual(verify(items,raw,'pb',reference_raw=reference)['formulaChecks'],300)
        with self.assertRaisesRegex(AssertionError,'formula'):
            verify(items,raw,'pb')
