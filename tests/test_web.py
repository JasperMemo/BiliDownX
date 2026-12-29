import json

import httpx
import pytest

from kilidown.domain import Failure
from kilidown.entrypoints import cli, web

URL = "http://127.0.0.1:8765"


@pytest.fixture
async def api(client, tmp_path):
    transport = httpx.ASGITransport(app=web.create_app(client, tmp_path))
    async with httpx.AsyncClient(transport=transport, base_url=URL) as http:
        bootstrap = await http.get("/api/bootstrap")
        assert bootstrap.headers["cache-control"] == "no-store"
        http.headers["X-Kilidown-Token"] = bootstrap.json()["data"]["token"]
        yield http


async def test_guard(api, store):
    for headers in (
        {"Origin": "http://127.0.0.1:8766"},
        {"Host": "attacker.example"},
        {"Origin": "null"},
        {"Sec-Fetch-Site": "cross-site"},
    ):
        assert (await api.get("/api/bootstrap", headers=headers)).status_code == 403
    for token in ("wrong", None):
        if token:
            api.headers["X-Kilidown-Token"] = token
        else:
            del api.headers["X-Kilidown-Token"]
        response = await api.post("/api/jobs", json={"inputs": ["AV1"]})
        assert response.status_code == 403
        assert response.json()["error"]["code"] == "ERR_CSRF"
    assert not store.recent()


async def test_static(api, tmp_path):
    assert (await api.get("/")).status_code == 404
    assert (await api.get("/assets/brand/logo.png")).status_code == 404
    for url, path in [
        ("/", "web/index.html"),
        ("/static/app.js", "web/app.js"),
        ("/assets/brand/logo.png", "assets/brand/logo.png"),
    ]:
        file = tmp_path / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(b"data")
        assert (await api.get(url)).content == b"data"
    assert (await api.get("/static/%2e%2e/home/config.toml")).status_code == 404


async def test_jobs_and_sse(api):
    body = {"inputs": ["AV1"], "idempotency_key": "offline"}
    result = await api.post("/api/jobs", json=body, headers={"Origin": URL})
    jid = result.json()["data"]["job_id"]
    assert (await api.post("/api/jobs", json=body)).json()["data"]["job_id"] == jid
    assert len((await api.get("/api/jobs")).json()["data"]["jobs"]) == 1
    path = "/api/jobs/" + jid
    assert (await api.get(path + "?detail=items")).json()["data"]["items"]
    for action in ("pause", "resume", "cancel"):
        assert (await api.post(path + "/" + action)).json()["data"]["action"] == action
    events = await api.get(path + "/events")
    assert events.headers["content-type"].startswith("text/event-stream")
    assert events.text.startswith("event: job.snapshot\ndata: ")
    assert json.loads(events.text.split("data: ")[1])["data"]["status"] == "cancelled"
    assert (await api.get("/api/jobs/unknown/events")).status_code == 404


async def test_api(api, client, monkeypatch):
    for path in ("health", "settings", "auth/status", "presets", "library?limit=1"):
        assert (await api.get("/api/" + path)).json()["ok"]
    monkeypatch.setattr(client, "inspect", lambda value, formats: {"input": value})
    assert (await api.post("/api/inspect", json={"input": "AV1"})).json()["data"]["input"] == "AV1"
    assert (await api.post("/api/library/verify", json={"deep": True})).json()["data"]["valid"]
    assert (await api.post("/api/presets", json={"preset_id": "demo"})).json()["ok"]
    assert (await api.get("/api/presets/demo")).json()["data"]["preset_id"] == "demo"
    batch = {"manifest": {"items": ["AV1"]}}
    assert (await api.post("/api/batch/validate", json=batch)).json()["data"]["status"] == "dry_run"
    assert not client.store.recent()
    assert (await api.post("/api/batch/submit", json=batch)).json()["data"]["job_id"]


async def test_errors(api):
    for response, status in [
        (await api.get("/api/unknown"), 404),
        (await api.post("/api/health"), 405),
        (await api.post("/api/jobs", content=b"{"), 400),
        (await api.post("/api/jobs", json={"cookie": "secret"}), 400),
        (await api.get("/api/library?limit=huge"), 400),
        (await api.post("/api/jobs", content=b"x" * (web.MAX_FILE + 1)), 413),
    ]:
        assert response.status_code == status
        assert not response.json()["ok"] and "secret" not in response.text


async def test_qr(api, monkeypatch):
    replies = iter(
        [
            {"url": "https://passport.bilibili.com/login", "qrcode_key": "private"},
            {"code": 86101},
            {"code": 86090},
            {"code": 0, "url": "https://www.bilibili.com/?SESSDATA=private"},
        ]
    )
    monkeypatch.setattr(web.Bili, "json", lambda *args: next(replies))
    monkeypatch.setattr(web.Bili, "nav", lambda self: {"isLogin": True, "uname": "Demo"})
    start = await api.post("/api/auth/qr/start")
    assert "private" not in start.text
    data = start.json()["data"]
    assert data["qr_data_url"].startswith("data:image/png")
    body = {"session_id": data["session_id"]}
    for status in ("waiting", "scanned", "authenticated"):
        reply = await api.post("/api/auth/qr/poll", json=body)
        assert reply.json()["data"]["status"] == status and "private" not in reply.text
    assert (await api.post("/api/auth/qr/poll", json=body)).status_code == 400
    assert not (await api.post("/api/auth/logout")).json()["data"]["authenticated"]


def test_binding(monkeypatch, capsys):
    import uvicorn

    for host in ("0.0.0.0", "::", "localhost"):
        with pytest.raises(Failure):
            cli.parse(["web", "serve", "--host", host])
        with pytest.raises(Failure):
            web.serve(host, 8765)
    calls = []
    monkeypatch.setattr(uvicorn, "run", lambda app, **kw: calls.append(kw))
    cli.dispatch(cli.parse(["web", "serve", "--port", "9012"]), False, 0)
    assert calls == [{"host": "127.0.0.1", "port": 9012, "proxy_headers": False, "access_log": False}]
    assert "http://127.0.0.1:9012/" in capsys.readouterr().out
