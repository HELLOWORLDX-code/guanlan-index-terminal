"""Execute the audit startup in Windows PowerShell 5, without any provider."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest


class AuditStartupTests(unittest.TestCase):
    def test_expanded_scope_contract_in_real_powershell(self):
        import sys
        source = (Path(__file__).resolve().parents[1] / 'tools/run_first5_monitoring_audit.ps1').read_text(encoding='utf-8-sig')
        for accepted, expected, passed in ((21, 21, True), (81, 81, True), (299, 299, True),
                (5, 21, False), (21, 5, False), (21, None, False),
                ('21', 21, False), (21, '21', False), (True, True, False),
                (4, 4, False), (300, 300, False)):
            with self.subTest(accepted=accepted, expected=expected), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                (root / 'tools').mkdir()
                patched = source.replace("$python = Join-Path $projectRoot 'runtime\\python\\python.exe'",
                    "$python = '" + sys.executable.replace("'", "''") + "'")
                script = root / 'tools/run-audit.ps1'
                script.write_text(patched, encoding='utf-8-sig')
                body = dict(status='pass', batch_status='success', accepted_monitoring_rows=accepted,
                    expected_monitoring_rows=expected, formal_valuation_rows=0,
                    desktop_status_envelope='verified', desktop_market_envelope='verified')
                (root / 'tools/audit_first5_monitoring_e2e.py').write_text(
                    'import json,sys\nb=' + repr(body) + '\nb["trade_date"]=sys.argv[-1]\nprint(json.dumps(b))\n', encoding='utf-8')
                (root / 'tools/audit_first5_monitoring_batch.py').write_text(
                    'import json,sys\nfrom pathlib import Path\nPath(__file__).with_suffix(".called").touch()\n'
                    "print(json.dumps(dict(status='pass',schema='guanlan-first5-monitoring-audit-v1',trade_date=sys.argv[-1],monitoring_only=True,formal_valuation='disabled')))\n", encoding='utf-8')
                powershell = Path(os.environ['SystemRoot']) / 'System32/WindowsPowerShell/v1.0/powershell.exe'
                result = subprocess.run([str(powershell), '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-File', str(script)], capture_output=True, timeout=20)
                self.assertEqual(result.returncode, 0 if passed else 1)
                self.assertEqual((root / 'tools/audit_first5_monitoring_batch.called').exists(), passed)
                if not passed:
                    diagnostics = list((root / 'runtime/monitoring_audit').glob('first5-task-diagnostic-*.json'))
                    self.assertEqual(len(diagnostics), 1)
                    self.assertEqual(json.loads(diagnostics[0].read_text())['stage'], 'e2e-contract')

    def test_success_from_scheduler_default_directory(self):
        """Blank task WorkingDirectory must not break either audit stage.

        Both children are isolated contract fixtures. No production audits,
        database, credentials, projections, or scheduled tasks are invoked.
        """
        import sys
        source = (Path(__file__).resolve().parents[1] / "tools" / "run_first5_monitoring_audit.ps1").read_text(encoding="utf-8-sig")
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "tools").mkdir()
            source = source.replace("$python = Join-Path $projectRoot 'runtime\\python\\python.exe'",
                                    "$python = '" + sys.executable.replace("'", "''") + "'")
            script = root / "tools" / "run-audit.ps1"
            script.write_text(source, encoding="utf-8-sig")
            (root / "tools/audit_first5_monitoring_e2e.py").write_text(
                "import json,sys\nprint(json.dumps(dict(status='pass',trade_date=sys.argv[-1],batch_status='success',accepted_monitoring_rows=5,expected_monitoring_rows=5,formal_valuation_rows=0,desktop_status_envelope='verified',desktop_market_envelope='verified')))\n",
                encoding="utf-8")
            (root / "tools/audit_first5_monitoring_batch.py").write_text(
                "import json,sys\nprint(json.dumps(dict(status='pass',schema='guanlan-first5-monitoring-audit-v1',trade_date=sys.argv[-1],monitoring_only=True,formal_valuation='disabled')))\n",
                encoding="utf-8")
            system32 = Path(os.environ["SystemRoot"]) / "System32"
            powershell = system32 / "WindowsPowerShell/v1.0/powershell.exe"
            result = subprocess.run([str(powershell), "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", str(script)],
                                    cwd=system32, capture_output=True, timeout=20)
            self.assertEqual(result.returncode, 0, "full success contract rejected from scheduler working directory")
            audit_dir = root / "runtime/monitoring_audit"
            checkpoints = list(audit_dir.glob("first5-task-checkpoint-*.json"))
            self.assertEqual(len(checkpoints), 1)
            self.assertEqual(json.loads(checkpoints[0].read_text())["stage"], "started")
            self.assertEqual(list(audit_dir.glob("first5-task-diagnostic-*.json")), [])

    def test_silent_child_failure_is_diagnosed(self):
        import sys
        source = (Path(__file__).resolve().parents[1] / "tools" / "run_first5_monitoring_audit.ps1").read_text(encoding="utf-8-sig")
        for stage in ("e2e", "batch"):
            with self.subTest(stage=stage), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                (root / "tools").mkdir()
                patched = source.replace("$python = Join-Path $projectRoot 'runtime\\python\\python.exe'",
                    "$python = '" + sys.executable.replace("'", "''") + "'")
                script = root / "tools/run-audit.ps1"
                script.write_text(patched, encoding="utf-8-sig")
                good = "import json,sys\nprint(json.dumps(dict(status='pass',trade_date=sys.argv[-1],batch_status='success',accepted_monitoring_rows=5,expected_monitoring_rows=5,formal_valuation_rows=0,desktop_status_envelope='verified',desktop_market_envelope='verified')))\n"
                silent = "import sys\nsys.exit(7)\n"
                (root / "tools/audit_first5_monitoring_e2e.py").write_text(silent if stage == "e2e" else good, encoding="utf-8")
                (root / "tools/audit_first5_monitoring_batch.py").write_text(silent, encoding="utf-8")
                powershell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
                result = subprocess.run([str(powershell), "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", str(script)], capture_output=True, timeout=20)
                self.assertEqual(result.returncode, 1)
                diagnostics = list((root / "runtime/monitoring_audit").glob("first5-task-diagnostic-*.json"))
                self.assertEqual(len(diagnostics), 1, "silent child failure lost its diagnostic")
                record = json.loads(diagnostics[0].read_text(encoding="utf-8"))
                self.assertEqual(record["stage"], stage + "-process")
                self.assertEqual(record["process_exit_code"], 7)
                self.assertEqual(record["output_count"], 0)
                self.assertEqual(record["status"], "invalid")

    def test_native_stderr_failure_keeps_bounded_diagnostic(self):
        source = (Path(__file__).resolve().parents[1] / "tools" / "run_first5_monitoring_audit.ps1").read_text(encoding="utf-8-sig")
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "tools").mkdir()
            # Run a local isolated child, never the production audit or provider.
            import sys
            source = source.replace("$python = Join-Path $projectRoot 'runtime\\python\\python.exe'",
                                    "$python = '" + sys.executable.replace("'", "''") + "'")
            script = root / "tools" / "run-audit.ps1"
            script.write_text(source, encoding="utf-8-sig")
            (root / "tools" / "audit_first5_monitoring_e2e.py").write_text(
                "import sys\nsys.stderr.write('isolated_child_error_DO_NOT_PERSIST\\n')\nsys.exit(7)\n", encoding="utf-8")
            powershell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
            result = subprocess.run([str(powershell), "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", str(script)], capture_output=True, timeout=20)
            self.assertEqual(result.returncode, 1)
            diagnostics = list((root / "runtime/monitoring_audit").glob("first5-task-diagnostic-*.json"))
            self.assertEqual(len(diagnostics), 1, "native stderr aborted before diagnostics")
            body = diagnostics[0].read_text(encoding="utf-8")
            self.assertNotIn("DO_NOT_PERSIST", body)
            record = json.loads(body)
            self.assertEqual(record["stage"], "e2e-process")
            self.assertEqual(record["process_exit_code"], 7)
            self.assertEqual(record["status"], "invalid")

    def test_helpers_are_callable_before_python_audit_starts(self):
        source = (Path(__file__).resolve().parents[1] / "tools" / "run_first5_monitoring_audit.ps1").read_text(encoding="utf-8-sig")
        prefix = source.split("$e2eArguments =", 1)[0]
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "tools").mkdir()
            script = root / "tools" / "audit-startup.ps1"
            script.write_text(prefix, encoding="utf-8-sig")
            powershell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
            result = subprocess.run([str(powershell), "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", str(script)], capture_output=True, timeout=20)
            self.assertEqual(result.returncode, 0, "PowerShell startup failed")
            checkpoints = list((root / "runtime/monitoring_audit").glob("first5-task-checkpoint-*.json"))
            self.assertEqual(len(checkpoints), 1)
            self.assertEqual(json.loads(checkpoints[0].read_text())["stage"], "started")

    def test_batch_stderr_failure_keeps_diagnostic_after_e2e_pass(self):
        import sys
        source = (Path(__file__).resolve().parents[1] / "tools" / "run_first5_monitoring_audit.ps1").read_text(encoding="utf-8-sig")
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "tools").mkdir()
            source = source.replace("$python = Join-Path $projectRoot 'runtime\\python\\python.exe'",
                                    "$python = '" + sys.executable.replace("'", "''") + "'")
            script = root / "tools" / "run-audit.ps1"
            script.write_text(source, encoding="utf-8-sig")
            # Only a local contract fixture: it cannot publish a production audit.
            (root / "tools" / "audit_first5_monitoring_e2e.py").write_text(
                "import json,sys\nprint(json.dumps(dict(status='pass',trade_date=sys.argv[-1],batch_status='success',accepted_monitoring_rows=5,expected_monitoring_rows=5,formal_valuation_rows=0,desktop_status_envelope='verified',desktop_market_envelope='verified')))\n", encoding="utf-8")
            (root / "tools" / "audit_first5_monitoring_batch.py").write_text(
                "import sys\nsys.stderr.write('batch_error_DO_NOT_PERSIST\\n')\nsys.exit(9)\n", encoding="utf-8")
            powershell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
            result = subprocess.run([str(powershell), "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", str(script)], capture_output=True, timeout=20)
            self.assertEqual(result.returncode, 1)
            diagnostics = list((root / "runtime/monitoring_audit").glob("first5-task-diagnostic-*.json"))
            self.assertEqual(len(diagnostics), 1)
            body = diagnostics[0].read_text(encoding="utf-8")
            self.assertNotIn("DO_NOT_PERSIST", body)
            record = json.loads(body)
            self.assertEqual(record["stage"], "batch-process")
            self.assertEqual(record["process_exit_code"], 9)
