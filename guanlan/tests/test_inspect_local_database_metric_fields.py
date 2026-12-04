from __future__ import annotations

import unittest

from tools.inspect_local_database_metric_fields import is_metric_field


class LocalMetricFieldMatcherTests(unittest.TestCase):
    def test_accepts_supported_valuation_field_names(self) -> None:
        for name in ("pe", "pe_ttm", "pe_lyr", "pb", "ps_ttm", "dividend_yield", "roe"):
            with self.subTest(name=name):
                self.assertTrue(is_metric_field(name))

    def test_rejects_unrelated_columns_containing_short_tokens(self) -> None:
        for name in ("is_open", "period", "perspective", "superseded_at", "type"):
            with self.subTest(name=name):
                self.assertFalse(is_metric_field(name))


if __name__ == "__main__":
    unittest.main()
