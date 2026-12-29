import os
import queue
import secrets
import subprocess
import sys
from pathlib import Path

import httpx
import pytest

from kilidown.entrypoints.desktop import DesktopApp


@pytest.fixture
def host(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1]))
    from desktop import probe_host

    return probe_host


async def test_boundary_and_revocation():
    secret = secrets.token_hex(32)
    app = DesktopApp(41001, secret)
    session = "X-Kilidown-Session"
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://127.0.0.1:41001",
        headers={session: secret},
    ) as http:
        assert (await http.get("/api/jobs")).status_code == 200
        for path in (
            "/",
            "/static/index.html",
            "/api/health/",
            "/api/%68ealth",
            "/api/proxy",
            "/api/jobs/x/run",
        ):
            assert (await http.get(path)).status_code == 403
        for headers in (
            [("host", "127.0.0.1")],
            [("host", "127.0.0.1:41002")],
            [(session, secret), (session, secret)],
            [("origin", "http://127.0.0.1:41001"), ("origin", "null")],
        ):
            assert (await http.get("/api/health", headers=headers)).status_code == 403
        app.revoke()
        assert (await http.get("/api/bootstrap")).status_code == 403


def test_stop_eof_restart_and_independent_process(host):
    home = Path(os.environ["KILIDOWN_HOME"])
    with subprocess.Popen(
        [sys.executable, "-c", "import sys; sys.stdin.buffer.read()"],
        stdin=subprocess.PIPE,
    ) as independent:
        try:
            with host.running(home) as first:
                first.exercise()
            assert independent.poll() is None
            with host.running(home, eof=True) as second:
                second.request("/api/health", headers={"X-Kilidown-Session": first.secret}, expected=403)
            assert independent.poll() is None
        finally:
            independent.stdin.close()
            assert independent.wait(timeout=3) == 0


def test_startup_timeout_reaps_only_owned_process(host, monkeypatch):
    home = Path(os.environ["KILIDOWN_HOME"])
    process = host.launch(home)
    monkeypatch.setattr(host, "launch", lambda _: process)
    with pytest.raises(queue.Empty), host.running(home, timeout=0):
        pytest.fail("unexpected readiness")
    assert process.poll() is not None


def test_invalid_handshake_is_redacted(host):
    with host.launch(Path(os.environ["KILIDOWN_HOME"])) as process:
        out, err = process.communicate(b'{"v":1,"secret":"invalid","instance":"probe"}\n', timeout=10)
        assert process.returncode != 0
        assert not out and err.strip() == b"Sidecar startup or transport failure"
