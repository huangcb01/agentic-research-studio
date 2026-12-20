"""Blocking intent must work on NAS clients with only nonblocking flock."""

import errno
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from superaris.platform import FileLock, LockBusy


@unittest.skipIf(os.name == 'nt', 'POSIX flock compatibility')
class PosixFileLockTests(unittest.TestCase):
    def test_blocking_intent_uses_nonblocking_kernel_call(self):
        import fcntl
        original = fcntl.flock
        calls = []

        def nas_flock(stream, operation):
            calls.append(operation)
            if operation == fcntl.LOCK_EX:
                raise OSError(errno.ENOSYS, 'Blocking flock is unavailable on this NAS')
            return original(stream, operation)

        with tempfile.TemporaryDirectory() as directory:
            with patch('fcntl.flock', side_effect=nas_flock):
                with FileLock(Path(directory) / 'lock', blocking=True):
                    self.assertEqual(calls, [fcntl.LOCK_EX | fcntl.LOCK_NB])
        self.assertEqual(calls[-1], fcntl.LOCK_UN)

    def test_blocking_intent_retries_contention_without_reopening(self):
        import fcntl
        with tempfile.TemporaryDirectory() as directory:
            with patch('fcntl.flock', side_effect=[BlockingIOError(errno.EAGAIN, 'busy'), None, None]) as flock:
                with patch('superaris.platform.time.sleep') as sleep:
                    with FileLock(Path(directory) / 'lock', blocking=True):
                        sleep.assert_called_once_with(0.05)
                    self.assertEqual(flock.call_count, 3)
                    self.assertIs(flock.call_args_list[0].args[0], flock.call_args_list[1].args[0])
                    self.assertEqual(flock.call_args_list[0].args[1], fcntl.LOCK_EX | fcntl.LOCK_NB)

    def test_nonblocking_contention_remains_lockbusy(self):
        with tempfile.TemporaryDirectory() as directory:
            lock = FileLock(Path(directory) / 'lock', blocking=False)
            with patch('fcntl.flock', side_effect=BlockingIOError(errno.EAGAIN, 'busy')):
                with self.assertRaises(LockBusy):
                    lock.acquire()
            self.assertIsNone(lock.stream)

    def test_actual_cross_process_exclusion_and_release(self):
        code = '''
from pathlib import Path
import sys
from superaris.platform import FileLock, LockBusy
try:
    with FileLock(Path(sys.argv[1]), blocking=False):
        pass
except LockBusy:
    raise SystemExit(3)
'''
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'lock'
            with FileLock(path, blocking=True):
                result = subprocess.run([sys.executable, '-c', code, str(path)], timeout=10)
                self.assertEqual(result.returncode, 3)
            result = subprocess.run([sys.executable, '-c', code, str(path)], timeout=10)
            self.assertEqual(result.returncode, 0)


if __name__ == '__main__':
    unittest.main()
