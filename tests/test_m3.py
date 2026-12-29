"""Standalone native boundaries. macOS behavior requires a native runner."""

import os
import subprocess
import sys
import time
from contextlib import ExitStack

import pytest

from kilidown.ports import processes


def test_darwin_import_without_win32():
    script = """
import sys
import subprocess
for name in ("pywintypes", "win32api", "win32file", "win32con", "win32job"):
    sys.modules[name] = None
if hasattr(subprocess, "CREATE_NO_WINDOW"):
    del subprocess.CREATE_NO_WINDOW
sys.platform = "darwin"
from kilidown.core import spawner
from kilidown.adapters import downloaders
from kilidown.ports import processes
assert processes.launch_options() == {"start_new_session": True}
assert processes.launch_options(worker=True) == {"start_new_session": True}
assert spawner.managed()
"""
    subprocess.run([sys.executable, "-B", "-I", "-c", script], check=True, timeout=10)


def test_reject_linux(monkeypatch, tmp_path):
    monkeypatch.setattr(sys, "platform", "linux")
    for operation in (
        processes.launch_options,
        processes.managed,
        processes.engine_path,
        lambda: processes.ExclusiveLock(tmp_path / "lock"),
    ):
        with pytest.raises(NotImplementedError, match="linux"):
            operation()


def test_ten_contenders(tmp_path):
    path = tmp_path / "worker.lock"
    script = """
from pathlib import Path
import sys
from kilidown.ports.processes import ExclusiveLock

lock = ExclusiveLock(Path("worker.lock"))
print(lock.acquire(), flush=True)
sys.stdin.buffer.read(1)
lock.release()
"""
    with ExitStack() as stack:
        contenders = [
            stack.enter_context(
                subprocess.Popen(
                    [sys.executable, "-B", "-I", "-c", script],
                    cwd=tmp_path,
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                )
            )
            for _ in range(10)
        ]
        results = [proc.stdout.readline().strip() for proc in contenders]
        assert results.count(b"True") == 1
        assert results.count(b"False") == 9
        assert not processes.ExclusiveLock(path).acquire(timeout=0.05)
    with processes.ExclusiveLock(path):
        pass


@pytest.mark.skipif(sys.platform != "win32", reason="Job Object assignment")
def test_failed_assignment_keeps_gate_closed(tmp_path, monkeypatch):
    import win32job

    def reject(*args):
        raise PermissionError

    monkeypatch.setattr(win32job, "AssignProcessToJobObject", reject)
    argv = [sys.executable, "-c", "open('escaped', 'w').close()"]
    with pytest.raises(PermissionError), processes.engine_process(argv, tmp_path, os.environ):
        pytest.fail("gate opened")
    assert not (tmp_path / "escaped").exists()


_GRANDCHILD = """
from pathlib import Path
import time
from kilidown.ports.processes import ExclusiveLock
with ExclusiveLock(Path("grandchild.lock")):
    Path("ready").touch()
    time.sleep(25)
"""
_ENGINE = """
import subprocess, sys, time
subprocess.Popen([sys.executable, "-B", "-I", "-c", sys.argv[1]])
time.sleep(25)
"""
_OWNER = """
import os, sys, time
from kilidown.ports.processes import engine_process
with engine_process(sys.argv[1:], ".", os.environ):
    time.sleep(25)
"""


def wait_ready(work):
    deadline = time.monotonic() + 10
    while not (work / "ready").exists():
        assert time.monotonic() < deadline
        time.sleep(0.025)
    assert not processes.ExclusiveLock(work / "grandchild.lock").acquire()


@pytest.mark.parametrize("forced", [False, True])
def test_pause_or_owner_death_reaps_grandchild(tmp_path, forced):
    argv = [sys.executable, "-B", "-I", "-c", _ENGINE, _GRANDCHILD]
    if forced:
        with subprocess.Popen([sys.executable, "-B", "-I", "-c", _OWNER, *argv], cwd=tmp_path) as owner:
            try:
                wait_ready(tmp_path)
            finally:
                owner.kill()
    else:
        with (
            pytest.raises(InterruptedError),
            processes.engine_process(argv, tmp_path, os.environ) as proc,
        ):
            wait_ready(tmp_path)
            raise InterruptedError("paused")
        assert proc.returncode is not None
    with processes.ExclusiveLock(tmp_path / "grandchild.lock"):
        pass
