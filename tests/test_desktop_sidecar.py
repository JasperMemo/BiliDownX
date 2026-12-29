import os
import queue
import secrets
import subprocess
import sys
from pathlib import Path

import httpx
import pytest

from kilidown.core.client import Client
from kilidown.entrypoints.desktop import DesktopApp


@pytest.fixture
def host(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1]))
    from desktop import probe_host

    return probe_host


async def test_authenticated_routes(monkeypatch):
    monkeypatch.setattr(Client, "inspect", lambda self, value, *args, **kwargs: {"input": value})
    origin = "http://127.0.0.1:41001"
    secret = secrets.token_hex(32)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=DesktopApp(41001, secret)),
        base_url=origin,
        headers={"X-Kilidown-Session": secret, "Origin": origin},
    ) as http:
        token = (await http.get("/api/bootstrap")).json()["data"]["csrf_token"]
        for path in ("auth/status", "presets", "library", "settings"):
            assert (await http.get("/api/" + path)).status_code == 200
        for path in ("jobs/missing", "presets/missing", "library/missing"):
            assert (await http.get("/api/" + path)).status_code in (400, 404)

        writes = [
            ("POST", "/api/auth/qr/start"),
            ("POST", "/api/auth/qr/poll"),
            ("POST", "/api/auth/logout"),
            ("POST", "/api/inspect"),
            ("POST", "/api/jobs"),
            ("POST", "/api/jobs/a_B-1/pause"),
            ("POST", "/api/jobs/a_B-1/resume"),
            ("POST", "/api/jobs/a_B-1/cancel"),
            ("POST", "/api/jobs/a_B-1/retry_failed"),
            ("POST", "/api/batch/validate"),
            ("POST", "/api/batch/submit"),
            ("POST", "/api/presets"),
            ("PUT", "/api/presets/demo"),
            ("POST", "/api/library/verify"),
        ]
        for method, path in writes:
            assert (await http.request(method, path, content=b"{")).status_code == 403
            # Malformed JSON reaches Web validation without running the operation.
            response = await http.request(
                method, path, content=b"{", headers={"X-Kilidown-Token": token}
            )
            assert response.status_code == 400
            assert response.json()["error"]["code"] == "ERR_INVALID_INPUT"

        http.headers["X-Kilidown-Token"] = token
        result = await http.post("/api/inspect", json={"input": "AV1"})
        assert result.json()["data"] == {"input": "AV1"}
        batch = await http.post("/api/batch/validate", json={"manifest": {"items": ["AV1"]}})
        assert batch.json()["data"]["status"] == "dry_run"
        assert (await http.post("/api/jobs/missing/retry_failed", json={})).status_code == 404
        assert (await http.post("/api/settings", json={})).status_code == 405
        for method, path in (
            ("GET", "/api/inspect"),
            ("POST", "/api/auth/status"),
            ("POST", "/api/jobs/a/events"),
            ("POST", "/api/jobs/a/run"),
            ("POST", "/api/jobs/a.b/retry_failed"),
            ("POST", "/api/jobs/" + "x" * 129 + "/pause"),
            ("PUT", "/api/settings"),
            ("DELETE", "/api/presets/demo"),
            ("HEAD", "/api/health"),
        ):
            response = await http.request(method, path)
            assert response.status_code == 403
            assert secret not in response.text and token not in response.text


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
