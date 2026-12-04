from contextlib import contextmanager
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import desktop_monitoring_market_snapshot as market
from tools.market_publication_lock import market_publication_lock


@unittest.skipUnless(os.name == 'nt', 'Native Windows publisher')
class MarketPublicationLockTests(unittest.TestCase):
    def test_contention_timeout_and_exception_release(self):
        with tempfile.TemporaryDirectory() as root:
            directory = Path(root)
            with self.assertRaisesRegex(ValueError, 'body_failed'):
                with market_publication_lock(directory):
                    with self.assertRaisesRegex(TimeoutError, 'publication_busy'):
                        with market_publication_lock(directory, timeout=0.02):
                            self.fail('second owner entered')
                    raise ValueError('body_failed')
            with market_publication_lock(directory, timeout=0):
                pass

    def test_other_process_is_excluded_and_crash_releases_lock(self):
        with tempfile.TemporaryDirectory() as root:
            directory = Path(root)
            program = (
                "import sys;from pathlib import Path;sys.path.insert(0,sys.argv[1]);"
                "from tools.market_publication_lock import market_publication_lock;"
                "lock=market_publication_lock(Path(sys.argv[2]),timeout=0);"
                "lock.__enter__();print('owned',flush=True);sys.stdin.readline()")
            environment = {key: value for key, value in os.environ.items()
                           if not any(word in key.upper() for word in ('TOKEN','PROXY','SECRET','PASSWORD'))}
            with subprocess.Popen([sys.executable, '-I', '-B', '-c', program,
                                   str(Path(__file__).resolve().parents[1]), root],
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                  text=True, env=environment, creationflags=subprocess.CREATE_NO_WINDOW) as child:
                try:
                    self.assertEqual(child.stdout.readline().strip(), 'owned')
                    with self.assertRaisesRegex(TimeoutError, 'publication_busy'):
                        with market_publication_lock(directory, timeout=0.02):
                            self.fail('cross-process second owner entered')
                finally:
                    child.kill()  # only the test-owned helper; emulate process crash
                    child.communicate(timeout=5)
            with market_publication_lock(directory, timeout=0):
                pass

    def test_public_entry_holds_lock_for_entire_publisher(self):
        events = []
        @contextmanager
        def lock(directory):
            events.append('acquired')
            try:
                yield
            finally:
                events.append('released')

        def publish(*args, **kwargs):
            self.assertEqual(events, ['acquired'])
            events.append('publish')
            return 'written'

        with patch('tools.market_publication_lock.market_publication_lock', lock), \
             patch.object(market, '_write_local_monitoring_market_snapshot_locked', side_effect=publish):
            self.assertEqual(market.write_local_monitoring_market_snapshot(), 'written')
        self.assertEqual(events, ['acquired', 'publish', 'released'])


if __name__ == '__main__':
    unittest.main()
