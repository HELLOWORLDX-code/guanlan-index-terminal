"""Bounded, console-free daily check of the official CSI300 weight snapshot.

Default invocation is a read-only plan. --execute runs only on weekdays after
18:20 China time. Reuse the official-membership kernel mutex to serialize these
two source jobs; crashes release it automatically. No valuation or price task
is triggered here.
"""
import argparse
from datetime import datetime, time, timedelta, timezone
import json
import os
from pathlib import Path
import re
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from run_scheduled_membership import exclusive_run

ROOT = Path('E:/观澜指数估值软件/guanlan')
CST = timezone(timedelta(hours=8))
TIMEOUT = 120


def plan(now):
    if now.tzinfo is None:
        raise ValueError('timezone_required')
    local = now.astimezone(CST)
    reason = ('weekend' if local.weekday() >= 5 else
              'before_schedule_window' if local.time() < time(18, 20) else '')
    return {'status': 'skipped' if reason else 'ready', 'reason': reason,
            'indexCode': '000300.CSI', 'scope': 'dated_weights_personal_local_only',
            'checkedAt': now.isoformat(), 'dailyWeights': False}


def invoke_update():
    env = {key: value for key, value in os.environ.items()
           if not any(word in key.upper() for word in ('TOKEN', 'SECRET', 'PASSWORD', 'PROXY'))}
    return subprocess.run([str(ROOT / 'runtime/python/python.exe'), '-E', '-B',
        str(ROOT / 'tools/weights_auto_update.py'), '--online', '--update'],
        cwd=ROOT, env=env, timeout=TIMEOUT, capture_output=True, check=False,
        creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))


def execute(now, *, invoke=invoke_update, lock=exclusive_run):
    result = plan(now)
    if result['status'] != 'ready':
        return result
    try:
        with lock() as acquired:
            if not acquired:
                return {**result, 'status': 'busy', 'reason': 'official_source_update_running'}
            child = invoke()
    except subprocess.TimeoutExpired:
        return {**result, 'status': 'failed', 'reason': 'weights_update_timeout'}
    except OSError:
        return {**result, 'status': 'failed', 'reason': 'weights_update_unavailable'}
    if child.returncode != 0:
        return {**result, 'status': 'failed', 'reason': 'weights_update_rejected'}
    try:
        if not isinstance(child.stdout, bytes) or len(child.stdout) > 65536:
            raise ValueError('invalid_output')
        data = json.loads(child.stdout)
        if (not isinstance(data, dict) or data.get('indexCode') != '000300.CSI'
                or data.get('status') not in {'updated', 'unchanged'}
                or data.get('desktopPublished') is not True or data.get('count') != 300
                or data.get('mode') != 'online' or data.get('dailyWeights') is not False
                or not isinstance(data.get('runId'), str)
                or not re.fullmatch('[0-9a-f]{32}', data['runId'])):
            raise ValueError('invalid_identity_or_status')
        checked = datetime.fromisoformat(data['checkedAt'])
        source = datetime.strptime(data['sourceDate'], '%Y-%m-%d').date()
        if (checked.tzinfo is None or checked < now or checked > now + timedelta(seconds=TIMEOUT)
                or data['sourceDate'] != data['acceptedDate']
                or source > checked.astimezone(CST).date()):
            raise ValueError('invalid_dates')
    except (ValueError, TypeError, KeyError, UnicodeError):
        return {**result, 'status': 'failed', 'reason': 'weights_update_result_invalid'}
    return {**result, 'status': 'success', 'sourceDate': data['acceptedDate'],
            'updateStatus': data['status'], 'runId': data['runId'], 'desktopPublished': True}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--execute', action='store_true')
    args = parser.parse_args()
    now = datetime.now(timezone.utc)
    result = execute(now) if args.execute else plan(now)
    if sys.stdout is not None:  # pythonw deliberately has no console stream.
        print(json.dumps(result, ensure_ascii=True))
    return 0 if result['status'] in {'ready', 'success', 'skipped'} else 1


if __name__ == '__main__':
    raise SystemExit(main())
