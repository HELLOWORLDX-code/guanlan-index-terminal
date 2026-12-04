"""Bounded deployment tests; original guard precedes candidate imports."""
from pathlib import Path
import hashlib
import importlib.util
import io
import json
import os
import sys
import tempfile
import unittest

STAGE = Path(__file__).resolve().parent
PROJECT = Path("E:/观澜指数估值软件/guanlan")
GUARD = PROJECT / "tools/offline_test_guard.py"
GUARD_SHA = "699008F4AE28FA16A2463C61D01B5D0DDA17FF105B2D46DF68803B384AF92EE1"
PYTHON_SHA = "EF8F51028AC5329641985112F8EFB1C2D4C47C86B8011DDF7E6FAE21E2B4E5A1"
CORE_SHA = "8232B2444BB83A975689E88F9CAA9850C2303D7C6B34D98223E406DAB97BDCCC"


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


class SafeResult(unittest.TextTestResult):
    def _exc_info_to_string(self, err, test):
        # No traceback source/linecache lookup outside the test fixture.
        return err[0].__name__ + ": bounded isolated test failed"


def main():
    assert Path(sys.executable).resolve() == (PROJECT / "runtime/python/python.exe").resolve()
    assert hashlib.sha256(Path(sys.executable).read_bytes()).hexdigest().upper() == PYTHON_SHA
    assert hashlib.sha256(GUARD.read_bytes()).hexdigest().upper() == GUARD_SHA
    guard_module = load("ui_refresh_deployment_original_guard", GUARD)
    run_root = Path(tempfile.mkdtemp(prefix="guanlan-offline-", dir=STAGE))
    for name in ("tmp", "work", "profile/Local", "profile/Roaming"):
        (run_root / name).mkdir(parents=True, exist_ok=True)
    guard = guard_module.Guard(PROJECT, run_root)
    guard.install()
    os.chdir(run_root / "work")
    core_path = STAGE / "install_chart_release.py"
    assert hashlib.sha256(core_path.read_bytes()).hexdigest().upper() == CORE_SHA
    core = load("ui_refresh_deployment_core_under_guard", core_path)
    tests = load("ui_refresh_deployment_tests_under_guard", STAGE / "test_ui_deployment.py")
    tests.CORE, tests.RUN_ROOT = core, run_root
    suite = unittest.defaultTestLoader.loadTestsFromModule(tests)
    log = io.StringIO()
    result = unittest.TextTestRunner(stream=log, verbosity=2, resultclass=SafeResult).run(suite)
    errors = guard.finish()
    passed = result.wasSuccessful() and not errors
    summary = {
        "status": "PASS" if passed else "BLOCK", "testsRun": result.testsRun,
        "failures": len(result.failures), "errors": len(result.errors), "guardErrors": errors,
        "runTempDirectory": str(run_root), "guardSha256": GUARD_SHA, "pythonSha256": PYTHON_SHA,
        "coreSha256": CORE_SHA, "productionApply": False, "productionDatabaseConnections": 0,
        "testSha256": hashlib.sha256((STAGE / "test_ui_deployment.py").read_bytes()).hexdigest().upper(),
    }
    (run_root / "test-log.txt").write_text(log.getvalue(), encoding="utf-8")
    (run_root / "result.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(json.dumps(summary))
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
