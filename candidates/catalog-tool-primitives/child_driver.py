"""Synthetic fixture driver; parent guard bootstraps this child first."""
import importlib.util
import os
from pathlib import Path
import sys
import time

CARD = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("synthetic_tests", CARD / "test_catalog_tool_release.py")
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
root, action, event = Path(sys.argv[1]), sys.argv[2], sys.argv[3]
core, tool = module.construct(root, fault=lambda value: os._exit(77) if value == event else None)
with core.install_lock(tool.stage):
    if action == "hold":
        (root / "lock-ready").write_bytes(b"ready")
        deadline = time.monotonic() + 8
        while not (root / "lock-release").exists():
            if time.monotonic() > deadline:
                raise SystemExit(2)
            time.sleep(.03)
    elif action == "apply":
        tool.apply()
    elif action == "rollback":
        tool.rollback()
    elif action == "recover":
        tool.recover()
    else:
        raise SystemExit(2)
