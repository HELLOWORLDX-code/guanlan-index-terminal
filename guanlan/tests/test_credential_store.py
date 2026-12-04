"""Offline tests for the current-user DPAPI token vault; no production credential is read."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import sys

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

import credential_store


class CredentialStoreTests(unittest.TestCase):
    def test_current_user_dpapi_round_trip_never_persists_plaintext(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            vault = Path(directory) / "tushare-token.dpapi.json"
            token = "offline-dpapi-test-token-123456"
            credential_store.store_tushare_token(token, vault)
            self.assertEqual(credential_store.load_tushare_token(vault), token)
            self.assertNotIn(token.encode("utf-8"), vault.read_bytes())

    def test_existing_vault_requires_explicit_replace(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            vault = Path(directory) / "tushare-token.dpapi.json"
            credential_store.store_tushare_token("first-offline-token", vault)
            with self.assertRaises(FileExistsError):
                credential_store.store_tushare_token("second-offline-token", vault)
            credential_store.store_tushare_token("second-offline-token", vault, replace=True)
            self.assertEqual(credential_store.load_tushare_token(vault), "second-offline-token")

    def test_malformed_or_missing_vault_is_default_deny(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            vault = Path(directory) / "tushare-token.dpapi.json"
            self.assertIsNone(credential_store.load_tushare_token(vault))
            vault.write_text('{"schema":"unexpected","ciphertext":"not-base64"}', encoding="utf-8")
            self.assertIsNone(credential_store.load_tushare_token(vault))


if __name__ == "__main__":
    unittest.main()
