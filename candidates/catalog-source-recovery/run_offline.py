"""Guard-first isolated source-cache recovery verification, never production apply."""
from __future__ import annotations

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
GUARD_PATH = PROJECT / "tools" / "offline_test_guard.py"
PYTHON_PATH = PROJECT / "runtime" / "python" / "python.exe"
PINS = {
    PYTHON_PATH: "EF8F51028AC5329641985112F8EFB1C2D4C47C86B8011DDF7E6FAE21E2B4E5A1",
    PROJECT / "tools" / "refresh_desktop_catalog_snapshot.py": "880B451908BAAEA829246E5F9C7E55FF05B016123E8EBEC6A0F12725893D355E",
    PROJECT / "tools" / "desktop_runtime_history_bridge.py": "A108668660A590F23DD6DC7844C19838D4049112AA077E9A4E8DF9CD518029F0",
    PROJECT / "tools" / "publish_desktop_runtime_history.py": "0F5180395D8853EABD964850904FF872BE15F3EF58783A4C118F5C46E79DD2D5",
    GUARD_PATH: "699008F4AE28FA16A2463C61D01B5D0DDA17FF105B2D46DF68803B384AF92EE1",
    CARD / "original" / "refresh_desktop_catalog_snapshot.py": "880B451908BAAEA829246E5F9C7E55FF05B016123E8EBEC6A0F12725893D355E",
}


def digest(path: Path) -> dict[str, object]:
    raw = path.read_bytes()
    return {"bytes": len(raw), "sha256": hashlib.sha256(raw).hexdigest().upper()}


def input_snapshot() -> dict[str, dict[str, object]]:
    paths = set(PINS) | {Path(__file__).resolve(), CARD / "TASK.md"}
    for directory in (CARD / "candidate", CARD / "tests", CARD / "qa"):
        paths.update(directory.glob("*.py"))
    return {str(path): digest(path) for path in sorted(paths)}


def load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise ValueError("test_module_unavailable")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--label", default="root")
    parser.add_argument("--test-file", choices=("tests/test_catalog_source_recovery.py", "qa/test_independent_source_recovery.py"),
                        default="tests/test_catalog_source_recovery.py")
    args = parser.parse_args()
    if not re.fullmatch(r"[a-z0-9_-]{1,40}", args.label):
        raise ValueError("test_label_invalid")
    if Path(sys.executable).resolve() != PYTHON_PATH.resolve():
        raise ValueError("test_python_runtime_invalid")
    before = input_snapshot()
    for path, expected in PINS.items():
        if before[str(path)]["sha256"] != expected:
            raise ValueError("trusted_input_drift")
    run_root = Path(tempfile.mkdtemp(prefix="guanlan-offline-", dir=CARD))
    for directory in ("tmp", "work", "profile/Local", "profile/Roaming"):
        (run_root / directory).mkdir(parents=True, exist_ok=False)
    # The only dynamic import before guard installation is the exact pinned guard.
    trusted = load_module("catalog_recovery_trusted_guard", GUARD_PATH)
    guard = trusted.Guard(PROJECT, run_root, read_only_databases=(),
                          denied_read_roots=(PROJECT / "data" / "guanlan_mvp.db",))
    guard.install()
    os.chdir(run_root / "work")
    outcome: dict[str, object] = {
        "task": "CATALOG-SOURCE-RECOVERY-1003", "label": args.label, "status": "BLOCK",
        "testFile": args.test_file, "runTempDirectory": str(run_root),
        "productionApply": False, "productionDatabaseConnections": 0,
        "financialSourceCalls": 0, "guiOpened": False, "before": before,
    }
    result = None
    try:
        test = load_module("catalog_recovery_tests_" + args.label.replace("-", "_"), CARD / args.test_file)
        result = test.run_suite(run_root)
        if not isinstance(result, unittest.TestResult) or result.testsRun <= 0:
            raise ValueError("test_result_invalid")
        outcome.update(testsRun=result.testsRun, failures=len(result.failures), errors=len(result.errors),
                       skipped=len(result.skipped), expectedFailures=len(result.expectedFailures),
                       unexpectedSuccesses=len(result.unexpectedSuccesses))
    except BaseException as error:
        # Do not persist arbitrary exception strings or test values.
        outcome.update(errorCode="isolated_test_runner_failed", errorType=type(error).__name__)
    finally:
        guard_errors = guard.finish()
        outcome["guardErrors"] = guard_errors
        outcome["guardChildCount"] = len(guard.children)
        outcome["ownedChildrenExited"] = all(child.poll() is not None for child in guard.children)
        try:
            after = input_snapshot()
            outcome["after"] = after
            outcome["inputGenerationUnchanged"] = after == before
        except (OSError, ValueError):
            outcome["inputGenerationUnchanged"] = False
        if (result is not None and result.wasSuccessful() and result.testsRun > 0
                and not result.skipped and not result.expectedFailures
                and not result.unexpectedSuccesses and not guard_errors
                and outcome["inputGenerationUnchanged"] and outcome["ownedChildrenExited"]
                and "errorCode" not in outcome):
            outcome["status"] = "PASS"
        with (run_root / "result.json").open("x", encoding="utf-8") as stream:
            json.dump(outcome, stream, ensure_ascii=True, indent=2)
        print(json.dumps({key: value for key, value in outcome.items() if key not in {"before", "after"}}, ensure_ascii=True))
    return 0 if outcome["status"] == "PASS" else 1


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, ValueError, ImportError):
        print(json.dumps({"task": "CATALOG-SOURCE-RECOVERY-1003", "status": "BLOCK", "errorCode": "trusted_preflight_failed"}))
        raise SystemExit(1)
