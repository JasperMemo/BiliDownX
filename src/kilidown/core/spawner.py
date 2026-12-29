"""Windows process and lock boundaries shared by all local entrypoints."""

import os
import subprocess
import sys
import time

import pywintypes
import win32api
import win32con
import win32file
import win32job

from kilidown.core.template import home, local_environment, within
from kilidown.domain import Failure


class FileLock:
    def __init__(self, name):
        self.path = within(home(), home() / name)
        self.handle = None

    def acquire(self, timeout=0):
        home().mkdir(exist_ok=True, parents=True)
        end = time.monotonic() + timeout
        while True:
            h = win32file.CreateFile(
                str(self.path),
                win32con.GENERIC_READ | win32con.GENERIC_WRITE,
                win32con.FILE_SHARE_READ | win32con.FILE_SHARE_WRITE,
                None,
                win32con.OPEN_ALWAYS,
                win32con.FILE_ATTRIBUTE_NORMAL,
                None,
            )
            try:
                win32api.SetHandleInformation(h, win32con.HANDLE_FLAG_INHERIT, 0)
                flags = win32con.LOCKFILE_EXCLUSIVE_LOCK | win32con.LOCKFILE_FAIL_IMMEDIATELY
                win32file.LockFileEx(h, flags, 0, 1, pywintypes.OVERLAPPED())
                self.handle = h
                return True
            except pywintypes.error as exc:
                h.Close()
                if exc.winerror != 33:
                    raise
                if time.monotonic() >= end:
                    return False
                time.sleep(0.025)

    def release(self):
        if self.handle is not None:
            try:
                win32file.UnlockFileEx(self.handle, 0, 1, pywintypes.OVERLAPPED())
            finally:
                self.handle.Close()
                self.handle = None

    def __enter__(self):
        if not self.acquire(3):
            raise Failure("STORAGE_BUSY")
        return self

    def __exit__(self, *args):
        self.release()


def managed():
    return bool(win32job.IsProcessInJob(win32api.GetCurrentProcess(), None))


def ensure_worker():
    """Never wait for a child's ready signal while holding its lifecycle mutex."""
    with FileLock("lifecycle.lock"):
        check = FileLock("worker.lock")
        if not check.acquire():
            return "running"
        check.release()
        env = {
            k: v
            for k, v in os.environ.items()
            if k.upper()
            in {
                "SYSTEMROOT",
                "USERPROFILE",
                "LOCALAPPDATA",
                "APPDATA",
                "TEMP",
                "TMP",
                "PATH",
                "COMSPEC",
                "PATHEXT",
                "WINDIR",
            }
        }
        env.update(local_environment())
        env["KILIDOWN_HOME"] = str(home())
        try:
            proc = subprocess.Popen(
                [sys.executable, "-B", "-I", "-m", "kilidown.core.worker"],
                env=env,
                cwd=home(),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                close_fds=True,
                creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP,
            )
        except OSError:
            return "needs_resume"
    end = time.monotonic() + 0.35
    while time.monotonic() < end:
        if not check.acquire():
            return "running"
        check.release()
        if proc.poll() is not None:
            return "needs_resume"
        time.sleep(0.025)
    return "starting"
