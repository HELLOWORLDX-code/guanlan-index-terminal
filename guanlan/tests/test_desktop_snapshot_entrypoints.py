"""Regression tests for standalone local desktop-snapshot entrypoints.

The publishers are imported by the after-close chain, but operators also need
to be able to inspect them from a scheduled-task or maintenance working
directory.  This test intentionally runs each module from a temporary CWD;
``--help`` is ignored by the function-only modules and therefore performs no
database, network, credential, or snapshot write activity.
"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
ENTRYPOINTS = (
    "desktop_monitoring_snapshot.py",
    "desktop_runtime_metric_coverage_snapshot.py",
    "desktop_runtime_metric_observation_snapshot.py",
    "desktop_monitoring_market_snapshot.py",
    "desktop_research_evidence_snapshot.py",
    "desktop_retained_metric_observation_snapshot.py",
)


class DesktopSnapshotEntrypointTests(unittest.TestCase):
    def test_modules_import_from_an_unrelated_working_directory(self) -> None:
        # -I prevents a caller environment from providing accidental imports;
        # each module must resolve only its own project-local dependencies.
        # Keep the Windows process bootstrap variables required by CPython's
        # secure hash-randomization startup.  Dropping SystemRoot/TEMP made the
        # child fail before it could import the module and therefore tested an
        # invalid host environment rather than entrypoint isolation.
        child_environment = {
            key: os.environ[key]
            for key in ("PATH", "SystemRoot", "SYSTEMROOT", "WINDIR", "TEMP", "TMP")
            if os.environ.get(key)
        }
        with tempfile.TemporaryDirectory() as temporary_directory:
            for name in ENTRYPOINTS:
                with self.subTest(module=name):
                    completed = subprocess.run(
                        [sys.executable, "-I", "-B", str(ROOT / name), "--help"],
                        cwd=temporary_directory,
                        env=child_environment,
                        capture_output=True,
                        text=True,
                        check=False,
                        timeout=15,
                    )
                    self.assertEqual(completed.returncode, 0, completed.stderr)


if __name__ == "__main__":
    unittest.main()
