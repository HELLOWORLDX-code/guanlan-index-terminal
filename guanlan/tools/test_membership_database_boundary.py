"""Real CLI database boundary, with all network/publication work replaced."""
from contextlib import closing, redirect_stdout
import io
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

import check_official_membership as job


class MembershipDatabaseBoundaryTests(unittest.TestCase):
    def test_missing_database_fails_before_fetch_and_creates_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'data').mkdir()
            with patch.object(job, 'ROOT', root), patch.object(job.sys, 'argv',
                    ['check', '--online', '--update']), patch.object(job, 'check') as check:
                with self.assertRaises(sqlite3.OperationalError):
                    job.main()
                check.assert_not_called()
            self.assertFalse((root / 'data/guanlan_mvp.db').exists())

    def test_existing_database_preserved_and_closed_on_publish_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'data').mkdir()
            database = root / 'data/guanlan_mvp.db'
            with closing(sqlite3.connect(database)) as db:
                db.execute('CREATE TABLE sentinel(value)')
                db.execute("INSERT INTO sentinel VALUES('keep')")
                db.commit()
            handles = []
            def check(conn, **kwargs):
                handles.append(conn)
                return {'status': 'unchanged'}
            with patch.object(job, 'ROOT', root), patch.object(job.sys, 'argv',
                    ['check', '--online', '--update']), patch.object(job, 'check', side_effect=check), \
                    patch('publish_membership_snapshot.publish', side_effect=ValueError('test')), \
                    redirect_stdout(io.StringIO()):
                with self.assertRaises(SystemExit) as error:
                    job.main()
                self.assertEqual(error.exception.code, 2)
            with self.assertRaises(sqlite3.ProgrammingError):
                handles[0].execute('SELECT 1')
            with closing(sqlite3.connect(database)) as db:
                self.assertEqual(db.execute('SELECT value FROM sentinel').fetchone()[0], 'keep')


if __name__ == '__main__':
    unittest.main()
