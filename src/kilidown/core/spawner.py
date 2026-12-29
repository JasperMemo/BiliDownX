"""Worker lifecycle shared by all local entrypoints."""

import os
import subprocess
import sys
import time

from kilidown.ports.processes import ExclusiveLock, launch_options, managed, windows

__all__ = ["FileLock", "ensure_worker", "managed"]


class FileLock(ExclusiveLock):
    def __init__(self, name):
        windows()
        from kilidown.core.template import home, within

        super().__init__(within(home(), home() / name))


def ensure_worker():
    """Never wait for a child's ready signal while holding its lifecycle mutex."""
    windows()
    from kilidown.core.template import home, local_environment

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
                **launch_options(worker=True),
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
