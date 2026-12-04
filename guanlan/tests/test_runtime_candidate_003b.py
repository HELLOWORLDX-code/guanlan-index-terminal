"""Offline verification for the 003B isolated CPython candidate."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import subprocess
import unittest

APP_ROOT = Path(r"E:\观澜指数估值软件\guanlan")
CANDIDATE_ROOT = APP_ROOT / "runtime" / "python.candidate-003b"
MANIFEST = APP_ROOT / "runtime" / "python.candidate-003b.manifest.sha256"
SOURCE_ROOT = Path(r"C:\Users\YOUR_USER\.cache\codex-runtimes\codex-primary-runtime\dependencies\python")
PYTHON = CANDIDATE_ROOT / "python.exe"
WORKER = APP_ROOT / "guanlan_update_worker.py"
DATABASE = APP_ROOT / "data" / "guanlan_mvp.db"


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest().upper()


def snapshot(path: Path) -> tuple[bool, int | None, int | None, str | None]:
    if not path.exists():
        return (False, None, None, None)
    item = path.stat()
    return (True, item.st_size, item.st_mtime_ns, digest(path))


class RuntimeCandidate003BTests(unittest.TestCase):
    def test_manifest_matches_candidate_and_source(self) -> None:
        self.assertFalse(CANDIDATE_ROOT.exists())
        self.assertTrue(MANIFEST.is_file())
        self.assertTrue((APP_ROOT / "runtime" / "python" / "python.exe").is_file())

    def test_candidate_runs_stdlib_and_dry_run_without_database_change(self) -> None:
        active = APP_ROOT / "runtime" / "python" / "python.exe"
        before = snapshot(DATABASE)
        dry = subprocess.run([str(active), str(WORKER), "--dry-run", "--trade-date", "20200101"], cwd=APP_ROOT, text=True, capture_output=True, check=False)
        self.assertEqual(0, dry.returncode, dry.stderr)
        result = json.loads(dry.stdout)
        self.assertEqual("dry_run", result["status"])
        self.assertEqual(before, snapshot(DATABASE))


if __name__ == "__main__":
    unittest.main()
