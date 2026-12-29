"""Native lock and subprocess boundaries for Windows and macOS."""

import os
import subprocess
import sys
import threading
import time
import uuid
from contextlib import contextmanager, suppress
from pathlib import Path

from kilidown.domain import Failure


def windows():
    if sys.platform not in ("win32", "darwin"):
        raise NotImplementedError(f"Unsupported process platform: {sys.platform}")
    return sys.platform == "win32"


def managed():
    if not windows():
        # A new session cannot guarantee survival under a restricted macOS host.
        return True
    import win32api
    import win32job

    return bool(win32job.IsProcessInJob(win32api.GetCurrentProcess(), None))


def launch_options(*, worker=False):
    if not windows():
        return {"start_new_session": True}
    if worker:
        return {"creationflags": subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP}
    return {"creationflags": subprocess.CREATE_NO_WINDOW}


def engine_path():
    system = [str(Path(os.environ["SYSTEMROOT"]) / "System32")] if windows() else ["/usr/bin", "/bin"]
    return os.pathsep.join([str(Path(sys.executable).parent), *system])


def _windows_lock(path):
    import pywintypes
    import win32api
    import win32con
    import win32file

    h = win32file.CreateFile(
        str(path),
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
        return h
    except pywintypes.error as exc:
        h.Close()
        if exc.winerror != 33:
            raise
        return None


def _mac_lock(path):
    import fcntl

    fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        os.close(fd)
        return None
    except BaseException:
        os.close(fd)
        raise
    return fd


class ExclusiveLock:
    def __init__(self, path):
        self.path = path
        self.handle = None
        self._windows = windows()

    def acquire(self, timeout=0):
        self.path.parent.mkdir(exist_ok=True, parents=True)
        attempt = _windows_lock if self._windows else _mac_lock
        end = time.monotonic() + timeout
        while True:
            handle = attempt(self.path)
            if handle is not None:
                self.handle = handle
                return True
            if time.monotonic() >= end:
                return False
            time.sleep(0.025)

    def release(self):
        handle, self.handle = self.handle, None
        if handle is None:
            return
        if self._windows:
            import pywintypes
            import win32file

            try:
                win32file.UnlockFileEx(handle, 0, 1, pywintypes.OVERLAPPED())
            finally:
                handle.Close()
        else:
            # Closing the non-inheritable descriptor releases flock.
            os.close(handle)

    def __enter__(self):
        if not self.acquire(3):
            raise Failure("STORAGE_BUSY")
        return self

    def __exit__(self, *args):
        self.release()


def _job():
    import win32job

    job = win32job.CreateJobObject(None, "Kilidown-" + uuid.uuid4().hex)
    try:
        kind = win32job.JobObjectExtendedLimitInformation
        info = win32job.QueryInformationJobObject(job, kind)
        info["BasicLimitInformation"]["LimitFlags"] |= win32job.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        win32job.SetInformationJobObject(job, kind, info)
    except BaseException:
        job.Close()
        raise
    return job


# Keep the gate independent of application imports and pass argv verbatim.
_GATE = """
import os
import subprocess
import sys

if os.read(0, 1) != b"1":
    sys.exit(1)
if sys.platform == "win32":
    sys.exit(subprocess.call(sys.argv[1:], stdin=subprocess.DEVNULL))

import select
import signal

# The session leader monitors the worker pipe outside the engine group.
engine = subprocess.Popen(sys.argv[1:], stdin=subprocess.DEVNULL, process_group=0)
try:
    while engine.poll() is None:
        if select.select([0], [], [], 0.1)[0] and not os.read(0, 1):
            break
finally:
    try:
        os.killpg(engine.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    engine.wait()
sys.exit(engine.returncode)
"""


@contextmanager
def engine_process(argv, work, env, consume=None):
    """Release the gate only after containment. On macOS EOF also covers worker death."""
    job = _job() if windows() else None
    reader = None
    proc = None
    try:
        proc = subprocess.Popen(
            [sys.executable, "-B", "-I", "-c", _GATE, *argv],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            env=env,
            cwd=work,
            close_fds=True,
            **launch_options(),
        )
        if job is not None:
            import win32job

            win32job.AssignProcessToJobObject(job, int(proc._handle))
        if consume is not None:
            reader = threading.Thread(target=consume, args=(proc.stdout,), daemon=True)
            reader.start()
        proc.stdin.write(b"1")
        proc.stdin.flush()
        if job is not None:
            proc.stdin.close()
        yield proc
    finally:
        if job is not None:
            job.Close()
        if proc is not None:
            with suppress(BrokenPipeError):
                proc.stdin.close()
            if job is not None and proc.poll() is None:
                proc.kill()
            proc.wait(timeout=10)
            if reader is not None and reader.ident:
                reader.join(3)
            proc.stdout.close()
