"""Guard-first forward-recovery tests; no production Apply, DB or GUI."""
import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import unittest

CARD = Path(__file__).resolve().parent
PROJECT = Path(r"E:\观澜指数估值软件\guanlan")
PYTHON = PROJECT / "runtime/python/python.exe"
GUARD = PROJECT / "tools/offline_test_guard.py"
PREVIOUS = CARD.parent / "20261004-目录工具最小发布"
SOURCE = CARD.parent / "20261003-目录源双文件恢复"
PINS = {
    PYTHON: "EF8F51028AC5329641985112F8EFB1C2D4C47C86B8011DDF7E6FAE21E2B4E5A1",
    GUARD: "699008F4AE28FA16A2463C61D01B5D0DDA17FF105B2D46DF68803B384AF92EE1",
    PREVIOUS / "install_catalog_tool.py": "755E94E4BE2E45461180766CE7B50A8788009FF1F2AF6367C0B6525E9155115E",
    PREVIOUS / "CANDIDATE-FREEZE.json": "6AB566BD866B978F5DD593447DB5A31A180F99F06154355A397E3FE2AA597EA3",
    SOURCE / "CANDIDATE-FREEZE.json": "3CFE9F5864AD58C1FDAD09DCA678F77920D9F76D14B141C71ADDD8CC71FE8434",
    SOURCE / "candidate/refresh_desktop_catalog_snapshot.py": "29701C397BE670CD71507035F5745C16F721EBDDEF7F556341099E551BAA2922",
    PROJECT / "tools/refresh_desktop_catalog_snapshot.py": "880B451908BAAEA829246E5F9C7E55FF05B016123E8EBEC6A0F12725893D355E",
}

def digest(path):
    raw = path.read_bytes()
    return {"bytes": len(raw), "sha256": hashlib.sha256(raw).hexdigest().upper()}

def snapshot():
    paths = set(PINS) | set(CARD.glob("*.py")) | {CARD / "TASK.md"}
    return {str(path): digest(path) for path in sorted(paths)}

def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    value = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(value)
    return value

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--label", default="root")
    options = parser.parse_args()
    if not re.fullmatch(r"[a-z0-9_-]{1,40}", options.label) or Path(sys.executable).resolve() != PYTHON.resolve():
        raise ValueError("test_runtime_or_label_invalid")
    before = snapshot()
    if any(before[str(path)]["sha256"] != expected for path, expected in PINS.items()):
        raise ValueError("trusted_input_drift")
    run = Path(tempfile.mkdtemp(prefix="guanlan-offline-", dir=CARD))
    for relative in ("tmp", "work", "profile/Local", "profile/Roaming"):
        (run / relative).mkdir(parents=True)
    trusted = load("forward_trusted_guard", GUARD)
    guard = trusted.Guard(PROJECT, run, read_only_databases=(), denied_read_roots=(PROJECT / "data/guanlan_mvp.db",))
    guard.install()
    os.chdir(run / "work")
    outcome = {"task": "CATALOG-FORWARD-1004", "status": "BLOCK", "label": options.label,
               "before": before, "runTempDirectory": str(run), "productionApply": False,
               "productionDatabaseConnections": 0, "financialSourceCalls": 0, "guiOpened": False}
    result = None
    try:
        result = load("catalog_forward_tests", CARD / "test_catalog_forward.py").run_suite(run)
        if not isinstance(result, unittest.TestResult) or result.testsRun <= 0:
            raise ValueError("no_tests")
        outcome.update(testsRun=result.testsRun, failures=len(result.failures), errors=len(result.errors),
                       skipped=len(result.skipped), expectedFailures=len(result.expectedFailures),
                       unexpectedSuccesses=len(result.unexpectedSuccesses))
    except BaseException as error:
        outcome.update(errorCode="isolated_runner_failed", errorType=type(error).__name__)
    finally:
        outcome["guardErrors"] = guard.finish()
        outcome["guardChildCount"] = len(guard.children)
        outcome["ownedChildrenExited"] = all(child.poll() is not None for child in guard.children)
        try:
            outcome["after"] = snapshot()
            outcome["inputGenerationUnchanged"] = outcome["after"] == before
        except Exception:
            outcome["inputGenerationUnchanged"] = False
        if (result is not None and result.wasSuccessful() and result.testsRun > 0 and not result.skipped
                and not result.expectedFailures and not result.unexpectedSuccesses and not outcome["guardErrors"]
                and outcome["ownedChildrenExited"] and outcome["inputGenerationUnchanged"] and "errorCode" not in outcome):
            outcome["status"] = "PASS"
        with (run / "result.json").open("x", encoding="utf-8") as stream:
            json.dump(outcome, stream, ensure_ascii=True, indent=2)
        print(json.dumps({key: value for key, value in outcome.items() if key not in {"before", "after"}}, ensure_ascii=True))
    return 0 if outcome["status"] == "PASS" else 1

if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, ValueError, ImportError):
        print(json.dumps({"task": "CATALOG-FORWARD-1004", "status": "BLOCK", "errorCode": "trusted_preflight_failed"}))
        raise SystemExit(1)
