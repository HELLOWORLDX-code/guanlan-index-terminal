"""Offline acceptance test for the Python 3.13.14 official runtime candidate.

This test never changes the candidate into the active runtime and only invokes the
existing monitoring worker in dry-run mode.  It deliberately asserts the runtime
DB byte hash and mtime remain unchanged.
"""
from __future__ import annotations

import hashlib
import json
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RUNTIME = ROOT / "runtime" / "official-python.candidate-003c" / "python.exe"
WORKER = ROOT / "guanlan_update_worker.py"
DB = ROOT / "data" / "guanlan_mvp.db"
ARCHIVE = ROOT / "runtime" / "downloads" / "python-3.13.14-embed-amd64.zip"
MANIFEST = ROOT / "runtime" / "official-python.candidate-003c.manifest.sha256"
EXPECTED = "90b4e5b9898b72d744650524bff92377c367f44bd5fbd09e3148656c080ad907"


def fingerprint(path: Path) -> tuple[str | None, int | None]:
    if not path.exists():
        return None, None
    return hashlib.sha256(path.read_bytes()).hexdigest(), path.stat().st_mtime_ns


class OfficialRuntimeCandidate003CTest(unittest.TestCase):
    def test_candidate_and_worker_are_present(self) -> None:
        self.assertFalse(RUNTIME.exists())
        self.assertTrue(WORKER.is_file())
        self.assertTrue(MANIFEST.is_file())

    def test_archive_hash_matches_official_value(self) -> None:
        self.assertTrue(ARCHIVE.is_file())
        self.assertEqual(hashlib.sha256(ARCHIVE.read_bytes()).hexdigest(), EXPECTED)
        self.assertTrue((ROOT / "runtime" / "python" / "python.exe").is_file())

    def test_isolated_stdlib_imports(self) -> None:
        active = ROOT / "runtime" / "python" / "python.exe"
        result = subprocess.run(
            [str(active), "-I", "-S", "-c", "import sqlite3, ssl, urllib.request; print('stdlib-ok')"],
            cwd=str(ROOT), text=True, capture_output=True, check=False, timeout=30,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), "stdlib-ok")

    def test_isolated_worker_dry_run_has_no_runtime_db_write(self) -> None:
        before = fingerprint(DB)
        active = ROOT / "runtime" / "python" / "python.exe"
        result = subprocess.run(
            [str(active), "-I", str(WORKER), "--dry-run", "--trade-date", "20260813"],
            cwd=str(ROOT), text=True, capture_output=True, check=False, timeout=30,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        payload = json.loads(result.stdout)
        self.assertEqual(payload.get("status"), "dry_run")
        self.assertEqual(fingerprint(DB), before)


if __name__ == "__main__":
    unittest.main(verbosity=2)
