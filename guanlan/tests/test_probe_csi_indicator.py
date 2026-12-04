import copy
from datetime import date
import unittest

from tools.probe_csi_indicator import HEADERS, validate


class GenericCsiIndicatorCandidateTests(unittest.TestCase):
    def setUp(self):
        self.rows = [
            ["20260901", "000905", "中证500指数", "中证500",
             "CSI 500 Index", "CSI 500", 28.0, 29.0, 1.5, 1.6],
            ["20260831", "000905", "中证500指数", "中证500",
             "CSI 500 Index", "CSI 500", 27.0, 28.0, 1.4, 1.5],
        ]

    def check(self, rows=None, headers=None, source="000905", canonical="000905.CSI"):
        return validate(
            HEADERS if headers is None else headers,
            self.rows if rows is None else rows,
            date(2026, 9, 2), source, canonical,
        )

    def test_retains_source_field_identity_and_candidate_boundary(self):
        result = self.check()
        self.assertEqual(result["recordCount"], 2)
        self.assertEqual(result["indexCode"], "000905.CSI")
        self.assertEqual(result["sourceIdentity"]["chineseName"], "中证500")
        self.assertFalse(result["valuationEnabled"])
        self.assertFalse(result["psAvailable"])

    def test_rejects_prohibited_or_mismatched_identity(self):
        for source, canonical in (
            ("930903", "930903.CSI"),
            ("000905", "000300.CSI"),
            ("000905", "000905.INVALID"),
        ):
            with self.subTest(source=source, canonical=canonical):
                with self.assertRaises(ValueError):
                    self.check(source=source, canonical=canonical)

    def test_rejects_changed_row_identity(self):
        rows = copy.deepcopy(self.rows)
        rows[1][3] = "另一个指数"
        with self.assertRaises(ValueError):
            self.check(rows=rows)

    def test_rejects_schema_date_order_duplicate_and_invalid_values(self):
        cases = []
        cases.append((self.rows, HEADERS[::-1]))
        cases.append((self.rows[::-1], HEADERS))
        cases.append(([self.rows[0], self.rows[0]], HEADERS))
        bad = copy.deepcopy(self.rows); bad[0][6] = float("nan"); cases.append((bad, HEADERS))
        bad = copy.deepcopy(self.rows); bad[0][8] = -1; cases.append((bad, HEADERS))
        bad = copy.deepcopy(self.rows); bad[0][0] = "20260903"; cases.append((bad, HEADERS))
        for rows, headers in cases:
            with self.subTest(rows=rows):
                with self.assertRaises((ValueError, TypeError)):
                    self.check(rows=rows, headers=headers)


if __name__ == "__main__":
    unittest.main()
