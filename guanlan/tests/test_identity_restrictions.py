"""Installable, source-only identity restriction regression. No DB or API."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import identity_restrictions as guard


class InstalledIdentityRestrictionTests(unittest.TestCase):
    five = frozenset({"000995.SH", "000998.SH", "931052.SH", "931071.SH", "931079.SH"})

    def setUp(self):
        self.raw = guard.CONTRACT_FILE.read_bytes()
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "restriction.json"

    def test_installed_raw_anchor_and_exact_scope(self):
        self.assertEqual(hashlib.sha256(self.raw).hexdigest(), guard.CONTRACT_SHA256)
        guard.verify_restriction_contract(self.raw)
        self.assertEqual(guard.RESTRICTED_CANONICAL_CODES, self.five)
        body = json.loads(self.raw)
        self.assertEqual({row["canonical_code"] for row in body["restrictions"]}, self.five)
        for row in body["restrictions"]:
            self.assertEqual(row["provider_code"], row["canonical_code"])
            self.assertEqual(row["desktop_canonical_id"], row["canonical_code"].replace(".", ""))

    def assert_all_blocked(self):
        for code in self.five:
            with self.subTest(code=code), self.assertRaisesRegex(ValueError, "^index_identity_under_review$"):
                guard.assert_daily_query_allowed(code)

    def test_all_five_fixed_public_error(self):
        self.assert_all_blocked()

    def test_missing_file_does_not_release(self):
        with patch.object(guard, "CONTRACT_FILE", self.path):
            self.assert_all_blocked()

    def test_damaged_file_does_not_release(self):
        self.path.write_bytes(b'{"restrictions":[]}')
        with patch.object(guard, "CONTRACT_FILE", self.path):
            self.assert_all_blocked()

    def test_oversized_file_does_not_release(self):
        self.path.write_bytes(b"x" * (guard.MAX_CONTRACT_BYTES + 1))
        with patch.object(guard, "CONTRACT_FILE", self.path):
            self.assert_all_blocked()

    def test_file_read_failure_does_not_release(self):
        with patch.object(guard, "CONTRACT_FILE", self.path), patch.object(Path, "open", side_effect=PermissionError()):
            self.assert_all_blocked()

    def test_live_valid_to_missing_to_damaged_does_not_cache_a_release(self):
        guard.verify_restriction_contract(self.raw)
        self.assert_all_blocked()
        with patch.object(guard, "CONTRACT_FILE", self.path):
            self.assert_all_blocked()
            self.path.write_bytes(b"null")
            self.assert_all_blocked()

    def test_unconfirmed_and_original_holds_not_reclassified(self):
        controls = ("000996.SH", "000997.SH", "000999.SH", "000933.CSI", "000985.SH",
                    "931997.CSI", "H11167.CSI", "H11171.CSI", "H30401.CSI", "H30402.CSI")
        for code in controls:
            self.assertIsNone(guard.query_restriction_status(code))

    def test_restriction_is_not_a_prefix_or_suffix_alias(self):
        for code in ("000995.CSI", "000995.SZ", "000995SH", "000995", "000995.SH0", "000300.CSI"):
            self.assertIsNone(guard.query_restriction_status(code))

    def reject_rehashed_mutation(self, mutate):
        body = json.loads(self.raw)
        mutate(body)
        raw = json.dumps(body).encode("utf-8")
        with self.assertRaises(ValueError):
            guard.verify_restriction_contract(raw, hashlib.sha256(raw).hexdigest())

    def test_no_rehashed_removal_addition_or_replacement(self):
        self.reject_rehashed_mutation(lambda body: body["restrictions"].pop())
        self.reject_rehashed_mutation(lambda body: body["restrictions"].append(dict(body["restrictions"][0])))
        self.reject_rehashed_mutation(lambda body: body["restrictions"][0].update(provider_code="000995.CSI"))

    def test_no_expiry_or_permission_release(self):
        for field, value in (("expires_at", "2020-01-01"), ("expiry_releases_restrictions", True),
                             ("formal_valuation_enabled", True), ("changes_provider_routes", True)):
            self.reject_rehashed_mutation(lambda body, f=field, v=value: body.update({f: v}))

    def test_strict_boolean_and_duplicate_json_key(self):
        self.reject_rehashed_mutation(lambda body: body["restrictions"][0].update(block_daily_query=1))
        raw = self.raw.replace(b'"schema":', b'"schema":"duplicate","schema":', 1)
        with self.assertRaises(ValueError):
            guard.verify_restriction_contract(raw, hashlib.sha256(raw).hexdigest())


if __name__ == "__main__":
    unittest.main()
