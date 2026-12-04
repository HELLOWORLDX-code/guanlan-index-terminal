import unittest
from daily_valuation.service import missing_field_reason


class FieldAvailabilityReasonTests(unittest.TestCase):
    def test_snapshot_missing_fields_are_provider_specific(self):
        self.assertIn('不提供指数 PS-TTM', missing_field_reason('ps_ttm', True))
        self.assertIn('不提供指数股息率', missing_field_reason('dividend_yield', True))

    def test_generic_pe_is_not_static_pe(self):
        self.assertIn('不将普通 PE 自动当作静态 PE', missing_field_reason('pe_lyr', True))

    def test_missing_snapshot_does_not_assert_a_provider(self):
        for metric in ('ps_ttm', 'dividend_yield', 'pe_lyr', 'pe_ttm', 'pb'):
            self.assertEqual(missing_field_reason(metric, False), '该交易日缺少已验证指标')

    def test_supported_fields_remain_daily_gap(self):
        for metric in ('pe_ttm', 'pb'):
            self.assertEqual(missing_field_reason(metric, True), '该交易日缺少已验证指标')


if __name__ == '__main__': unittest.main()
