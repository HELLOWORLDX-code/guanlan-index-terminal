"""Compare installed and bundled CLI readers using real read-only chart queries."""
import json
import os
from datetime import date, timedelta
from pathlib import Path
import subprocess
import sys
import time

ROOT = Path(r'E:\观澜指数估值软件\guanlan')
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.verify_chart_http_parity import verify_payload

RUNTIMES = (Path(r'C:\Users\YOUR_USER\AppData\Local\Programs\Python\Python310\python.exe'),
            ROOT / 'runtime/python/python.exe')


def run():
    # No provider credentials/proxies/user Python configuration are inherited.
    env = {key: os.environ[key] for key in ('SystemRoot', 'WINDIR', 'TEMP', 'TMP') if key in os.environ}
    result = []
    end_date = date.today()
    start_date = end_date - timedelta(days=120)
    for code in ('000300.CSI', '000905.CSI', '000016.SH'):
        for metric in ('pe_ttm', 'pb'):
            outputs, elapsed = [], []
            for runtime in RUNTIMES:
                args = [str(runtime), '-I', '-B', str(ROOT / 'daily_valuation/cli.py'), 'chart',
                        '--code', code, '--metric', metric, '--chart-mode', 'valuation_band',
                        '--perspective', 'current', '--period', 'all',
                        '--start-date', start_date.isoformat(), '--end-date', end_date.isoformat()]
                start = time.monotonic()
                reply = subprocess.run(args, cwd=ROOT, env=env, capture_output=True,
                                       timeout=30, creationflags=subprocess.CREATE_NO_WINDOW)
                if reply.returncode != 0 or len(reply.stdout) > 32 * 1024 * 1024:
                    raise AssertionError('runtime_query_failed')
                outputs.append(json.loads(reply.stdout))
                elapsed.append(round(time.monotonic() - start, 3))
            for a, b in zip(outputs[0]['valuationSegments'], outputs[1]['valuationSegments']):
                if a != b:
                    differences = {k: [a.get(k), b.get(k)] for k in a.keys() | b.keys() if a.get(k) != b.get(k)}
                    raise AssertionError('runtime_segment_difference:' + json.dumps(differences))
            count = verify_payload(outputs[0], outputs[1], allow_missing_metric_rows=True)
            latest_date = outputs[0].get('latest', {}).get('tradeDate') if outputs[0].get('latest') else None
            result.append(dict(code=code, metric=metric, dailyRows=count,
                               queryStart=start_date.isoformat(), queryEnd=end_date.isoformat(),
                               latestTradeDate=latest_date,
                               installedSeconds=elapsed[0], bundledSeconds=elapsed[1], equal=True))
    return result


if __name__ == '__main__':
    print(json.dumps(run(), indent=2))
