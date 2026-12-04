"""Independent, bounded CSI300 membership job. Default is read-only planning.

Does not register a task, touch price tasks, use account credentials, or invent
daily holdings. Weekdays include exchange holidays: the official publisher's
source date remains authoritative and an unchanged file is a valid check.
"""
import argparse
from contextlib import contextmanager
from datetime import datetime, time, timedelta, timezone
import json
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path("E:/观澜指数估值软件/guanlan")
PYTHON = ROOT / "runtime/python/python.exe"
SCRIPT = ROOT / "tools/check_official_membership.py"
CST = timezone(timedelta(hours=8))
START = time(18, 10)
TIMEOUT_SECONDS = 120


def plan(now: datetime) -> dict:
    if now.tzinfo is None:
        raise ValueError("Timezone required")
    local = now.astimezone(CST)
    reason = "weekend" if local.weekday() >= 5 else "before_schedule_window" if local.time() < START else ""
    return {"status": "ready" if not reason else "skipped", "reason": reason,
        "checkedAt": local.isoformat(), "indexCode": "000300.CSI",
        "scope": "names_codes_exchanges_only", "timeoutSeconds": TIMEOUT_SECONDS}


@contextmanager
def exclusive_run():
    """Kernel mutex: released on a crash; never delete another run's lock file."""
    import ctypes
    from ctypes import wintypes
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
    kernel.CreateMutexW.restype = wintypes.HANDLE
    kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel.WaitForSingleObject.restype = wintypes.DWORD
    kernel.ReleaseMutex.argtypes = [wintypes.HANDLE]
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    handle = kernel.CreateMutexW(None, False, "Local\\Guanlan.CSI300.MembershipDaily.v1")
    if not handle:
        raise OSError("Membership mutex unavailable")
    owned = False
    try:
        wait = kernel.WaitForSingleObject(handle, 0)
        if wait not in (0, 0x80, 0x102):
            raise OSError("Membership mutex wait failed")
        owned = wait in (0, 0x80)
        yield owned
    finally:
        if owned:
            kernel.ReleaseMutex(handle)
        kernel.CloseHandle(handle)


def invoke_update():
    # No shell, no console flash, no inherited proxy/credential environment.
    env = {key: value for key, value in os.environ.items()
           if not any(word in key.upper() for word in ("TOKEN", "SECRET", "PASSWORD", "PROXY"))}
    return subprocess.run([str(PYTHON), "-E", "-B", str(SCRIPT), "--online", "--update"],
        cwd=str(ROOT), env=env, capture_output=True, timeout=TIMEOUT_SECONDS,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), check=False)


def execute(now: datetime, *, invoke=invoke_update, lock=exclusive_run) -> dict:
    result = plan(now)
    if result["status"] != "ready":
        return result  # No lock, database, subprocess, or network before window.
    try:
        with lock() as acquired:
            if not acquired:
                return {**result, "status": "busy", "reason": "membership_update_running"}
            child = invoke()
    except subprocess.TimeoutExpired:
        return {**result, "status": "failed", "reason": "membership_update_timeout"}
    except OSError:
        return {**result, "status": "failed", "reason": "membership_update_unavailable"}
    if child.returncode != 0:
        return {**result, "status": "failed", "reason": "membership_update_rejected"}
    try:
        if len(child.stdout) > 65536:
            raise ValueError("Oversized result")
        update = json.loads(child.stdout)
        if (not isinstance(update, dict) or update.get("status") not in {"updated", "unchanged"}
                or update.get("desktopPublished") is not True or update.get("count") != 300
                or update.get("mode") != "online" or not isinstance(update.get("runId"), str)):
            raise ValueError("Incomplete update")
        checked = datetime.fromisoformat(update["checkedAt"])
        source = datetime.strptime(update["acceptedDate"], "%Y-%m-%d").date()
        if (checked.tzinfo is None or checked < now or checked > now + timedelta(seconds=TIMEOUT_SECONDS)
                or source > checked.astimezone(CST).date() or update.get("sourceDate") != update["acceptedDate"]):
            raise ValueError("Invalid update dates")
    except (ValueError, TypeError, KeyError, UnicodeError):
        return {**result, "status": "failed", "reason": "membership_update_result_invalid"}
    return {**result, "status": "success", "sourceDate": update["acceptedDate"],
        "updateStatus": update["status"], "runId": update["runId"], "desktopPublished": True}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--execute", action="store_true")
    args = parser.parse_args(argv)
    now = datetime.now(timezone.utc)
    result = execute(now) if args.execute else plan(now)
    # The scheduled task deliberately uses pythonw.exe, where stdout is None.
    # A successful background update must not be converted into exit code 1 by
    # attempting to print to a non-existent console stream.
    if sys.stdout is not None:
        print(json.dumps(result, ensure_ascii=True))
    return 0 if result["status"] in {"ready", "success", "skipped"} else 1


if __name__ == "__main__":
    raise SystemExit(main())
