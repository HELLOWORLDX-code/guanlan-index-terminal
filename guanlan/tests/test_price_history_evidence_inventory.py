import unittest
from tools.audit_price_history_evidence import inventory, matches


class PriceHistoryInventoryTests(unittest.TestCase):
    def fixture(self):
        p=dict(code='000300.CSI',canonical_code='000300.CSI',provider_code='000300.SH',trade_date='20260828',
               source='Tushare',quality_status='accepted',variant='PR',receipt_digest='unit-test-digest',batch_id='test')
        r=dict(p,response_digest=p['receipt_digest'],status='accepted',target_trade_date=p['trade_date'],
               actual_data_date=p['trade_date'],license_status='tushare_entitled',api_or_file='index_daily',
               returned_fields='["close"]',units='{"close":"index_points"}')
        return p,r

    def test_matched(self):
        p,r=self.fixture(); self.assertTrue(matches(p,r,'000300.CSI'))

    def test_mismatch_fields(self):
        p,r=self.fixture()
        for key,value in {'canonical_code':'000905.CSI','actual_data_date':'20260827','variant':'TR',
                          'batch_id':'other','license_status':'unknown','units':'{"close":"currency"}',
                          'api_or_file':'index_dailybasic','returned_fields':'["pb"]'}.items():
            with self.subTest(key=key): self.assertFalse(matches(p,{**r,key:value},'000300.CSI'))

    def test_missing_receipt_is_not_promoted(self):
        p,r=self.fixture(); p['receipt_digest']=''
        report=inventory([p],[r],'000300.CSI')
        self.assertEqual(report['missingReceiptDays'],1)
        self.assertEqual(report['linkedEnvelopeDays'],0)

    def test_orphan_digest(self):
        p,r=self.fixture(); self.assertEqual(inventory([p],[],'000300.CSI')['unmatchedEnvelopeDays'],1)

    def test_year_windows_exclude_linked(self):
        p,r=self.fixture()
        prices=[p,{**p,'trade_date':'20251231','receipt_digest':''},{**p,'trade_date':'20250102','receipt_digest':''}]
        report=inventory(prices,[r],'000300.CSI')
        self.assertEqual(report['recheckWindows'],[dict(startDate='2025-01-02',endDate='2025-12-31',retainedDaysToCompare=2)])

    def test_duplicate(self):
        p,r=self.fixture()
        with self.assertRaisesRegex(ValueError,'duplicate'): inventory([p,p],[r],'000300.CSI')

    def test_malformed_units(self):
        p,r=self.fixture(); r['units']='[]'; self.assertFalse(matches(p,r,'000300.CSI'))
