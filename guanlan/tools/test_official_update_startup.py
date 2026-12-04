"""Exercise actual embedded-Python file startup without network or DB writes."""
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


class Startup(unittest.TestCase):
    def test_public_update_help_from_unrelated_directory(self):
        tools = Path(__file__).resolve().parent
        with tempfile.TemporaryDirectory() as cwd:
            for name in ('check_official_membership.py', 'weights_auto_update.py'):
                with self.subTest(script=name):
                    child = subprocess.run([sys.executable, '-E', '-B', str(tools / name), '--help'],
                        cwd=cwd, capture_output=True, timeout=15,
                        creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
                    self.assertEqual(0, child.returncode, child.stderr.decode(errors='replace'))
                    self.assertIn(b'--online', child.stdout)
                    self.assertIn(b'--update', child.stdout)


if __name__ == '__main__':
    unittest.main()
