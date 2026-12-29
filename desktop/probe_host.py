"""Minimal host for the desktop pipe protocol. Run with --smoke."""

import argparse
import http.client
import json
import os
import queue
import secrets
import socket
import subprocess
import sys
import tempfile
import threading
import time
from contextlib import contextmanager
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LOOPBACK = "127.0.0.1"
DRY_RUN = {"inputs": ["AV1"], "dry_run": True}


def check(condition, stage):
    if not condition:
        raise RuntimeError(stage)


def launch(home):
    env = dict(os.environ, KILIDOWN_HOME=str(home), PYTHONDONTWRITEBYTECODE="1")
    executable = sys.executable
    if sys.platform == "win32":
        # The venv redirector spawns a second PID. Own the interpreter directly.
        executable = sys._base_executable
        env["__PYVENV_LAUNCHER__"] = sys.executable
    return subprocess.Popen(
        [executable, "-s", "-m", "kilidown.entrypoints.desktop"],
        cwd=ROOT,
        env=env,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )


class Probe:
    def __init__(self):
        self.instance = secrets.token_hex(16)
        self.secret = secrets.token_hex(32)

    def start(self, process, timeout):
        self.pid = process.pid
        deadline = time.monotonic() + timeout
        frame = {"v": 1, "instance": self.instance, "secret": self.secret}
        process.stdin.write(json.dumps(frame).encode() + b"\n")
        process.stdin.flush()
        lines = queue.Queue()

        def receive():
            lines.put(process.stdout.readline(1025))

        threading.Thread(target=receive, daemon=True).start()
        line = lines.get(timeout=max(0, deadline - time.monotonic()))
        check(line.endswith(b"\n") and len(line) <= 1024, "framing")
        response = json.loads(line)
        self.port = response["port"]
        check(
            type(self.port) is int
            and 0 < self.port <= 65535
            and type(response["v"]) is int
            and type(response["pid"]) is int
            and response == {"v": 1, "instance": self.instance, "pid": process.pid, "port": self.port},
            "identity",
        )
        self.origin = f"http://{LOOPBACK}:{self.port}"
        remaining = deadline - time.monotonic()
        check(remaining > 0, "startup timeout")
        health = self.request("/api/health", timeout=remaining)
        check(
            health["status"] == "ok"
            and health["sqlite_version"]
            and health["sqlite_source_id"]
            and isinstance(health["ffmpeg_available"], bool)
            and health["worker_state"] == "idle",
            "health",
        )

    def request(self, path, *, headers=None, body=None, expected=200, timeout=3):
        fields = {"X-Kilidown-Session": self.secret, **(headers or {})}
        fields = {key: value for key, value in fields.items() if value is not None}
        connection = http.client.HTTPConnection(LOOPBACK, self.port, timeout=timeout)
        try:
            if body is None:
                connection.request("GET", path, headers=fields)
            else:
                fields["Content-Type"] = "application/json"
                connection.request("POST", path, json.dumps(body), fields)
            response = connection.getresponse()
            check(response.status == expected, "HTTP status")
            envelope = json.loads(response.read(1024 * 1024))
            check(envelope["ok"] is (expected == 200), "envelope")
            if expected == 200:
                return envelope["data"]
        finally:
            connection.close()

    def exercise(self):
        for path in (
            "/api/bootstrap",
            "/api/health",
            "/api/auth/status",
            "/api/jobs",
            "/api/library",
            "/api/jobs/x/events",
        ):
            for session in (None, "wrong"):
                self.request(path, headers={"X-Kilidown-Session": session}, expected=403)
        self.request("/api/health", headers={"Host": "127.0.0.1:1"}, expected=403)
        token = self.request("/api/bootstrap")["csrf_token"]
        fields = {"X-Kilidown-Token": token, "Origin": self.origin}
        check("logged_in" in self.request("/api/auth/status"), "auth status")
        self.request("/api/inspect", expected=403)
        self.request("/api/auth/status", headers=fields, body={}, expected=403)
        self.request("/api/jobs/x/run", headers=fields, body={}, expected=403)
        self.request("/api/inspect", headers={"Origin": self.origin}, body={}, expected=403)
        # Trigger input validation without contacting an external service.
        self.request("/api/inspect", headers=fields, body={}, expected=400)
        batch = self.request(
            "/api/batch/validate", headers=fields, body={"manifest": {"items": ["AV1"]}}
        )
        check(batch["status"] == "dry_run", "batch validation")
        self.request("/api/jobs/missing/retry_failed", headers=fields, body={}, expected=404)
        for change in (
            {"Origin": None},
            {"Origin": "http://localhost"},
            {"X-Kilidown-Token": None},
            {"X-Kilidown-Token": "wrong"},
        ):
            self.request("/api/jobs", headers=fields | change, body=DRY_RUN, expected=403)
        result = self.request("/api/jobs", headers=fields, body=DRY_RUN)
        check(result["status"] == "dry_run" and result["accepted_inputs"] == 1, "dry run")
        check(self.request("/api/jobs")["total"] == 0, "queue")


@contextmanager
def running(home, *, eof=False, timeout=10):
    probe = Probe()
    with launch(home) as process:
        try:
            probe.start(process, timeout)
            yield probe
            if not eof:
                process.stdin.write(b"stop\n")
                process.stdin.flush()
            else:
                process.stdin.close()
            check(process.wait(timeout=3) == 0, "shutdown")
            check(not process.stdout.read() and not process.stderr.read(), "unexpected output")
            with socket.socket() as sock:
                sock.settimeout(5)
                try:
                    sock.connect((LOOPBACK, probe.port))
                except ConnectionRefusedError:
                    pass
                else:
                    raise RuntimeError("port release")
        finally:
            if process.poll() is None:
                process.kill()
                process.wait(timeout=3)


def smoke():
    tmp = ROOT / ".kilidown-tmp"
    tmp.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=tmp) as directory:
        home = Path(directory)
        (home / "config.toml").write_text(
            "[roots]\ndefault=" + json.dumps(str(home / "archive")) + "\n", encoding="utf8"
        )
        with running(home) as first:
            first.exercise()
        print(f"PASS pid={first.pid} port={first.port} health auth CSRF dry_run stop released")
        with running(home, eof=True) as second:
            second.request("/api/health", headers={"X-Kilidown-Session": first.secret}, expected=403)
        print(f"PASS pid={second.pid} port={second.port} restart EOF released")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--smoke", action="store_true", required=True)
    parser.parse_args()
    try:
        smoke()
    except (
        OSError,
        ValueError,
        KeyError,
        TypeError,
        RuntimeError,
        queue.Empty,
        subprocess.TimeoutExpired,
        http.client.HTTPException,
    ) as exc:
        print(f"FAIL desktop smoke ({type(exc).__name__})")
        sys.exit(1)
