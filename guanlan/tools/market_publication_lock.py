"""Windows cross-process lock for the whole market read/merge/publish cycle.

The lock file stays in place; ownership is an OS byte-range lock, not file
existence. Process exit releases ownership without stale-lock deletion.
"""
from contextlib import contextmanager
import errno
import os
import time

from desktop_monitoring_snapshot import _is_safe_directory


@contextmanager
def market_publication_lock(directory, *, timeout=5.0):
    import msvcrt

    if not _is_safe_directory(directory):
        raise OSError('monitoring_market_lock_directory_invalid')
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / 'monitoring-market.publish.lock'
    if path.is_symlink():
        raise OSError('monitoring_market_lock_reparse_point')
    descriptor = os.open(path, os.O_RDWR | os.O_CREAT | os.O_BINARY, 0o600)
    owned = False
    try:
        deadline = time.monotonic() + timeout
        while True:
            try:
                os.lseek(descriptor, 0, os.SEEK_SET)
                msvcrt.locking(descriptor, msvcrt.LK_NBLCK, 1)
                owned = True
                break
            except OSError as error:
                if error.errno not in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
                    raise
                if time.monotonic() >= deadline:
                    raise TimeoutError('monitoring_market_publication_busy') from None
                time.sleep(min(0.05, max(0, deadline - time.monotonic())))
        yield
    finally:
        try:
            if owned:
                os.lseek(descriptor, 0, os.SEEK_SET)
                msvcrt.locking(descriptor, msvcrt.LK_UNLCK, 1)
        finally:
            os.close(descriptor)
