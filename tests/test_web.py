import asyncio
import json
import time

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
    snapshot, done, _ = events.text.split("\n\n")
    data = json.loads(snapshot.split("data: ", 1)[1])["data"]
    assert data["status"] == "cancelled" and data["progress_percent"] == 100
    assert done.startswith("event: done\n")
    assert (await api.get("/api/jobs/unknown/events")).status_code == 404


async def test_retry_guards(api, store):
    jid = store.submit({"inputs": ["AV1"]})["job_id"]
    path = f"/api/jobs/{jid}/retry_failed"
    assert (await api.post("/api/jobs/missing/retry_failed")).status_code == 404
    assert (await api.post(path)).status_code == 409
    store.control(jid, "pause")
    assert (await api.post(path)).status_code == 409
    store.control(jid, "cancel")
    token = api.headers.pop("X-Kilidown-Token")
    for headers in ({}, {"X-Kilidown-Token": "wrong"}):
        response = await api.post(path, headers=headers)
        assert response.status_code == 403 and token not in response.text
    api.headers["X-Kilidown-Token"] = token
    store.hit("RATE_LIMITED_412")
    response = await api.post(path)
    assert response.status_code == 429
    info = response.json()["error"]
    assert info["next_retry"] > time.time() and info["retry_after_sec"] > 0
    assert store.status(jid)["status"] == "cancelled"


async def test_retry_wait_summary(api, store):
    jid = store.submit({"inputs": ["AV1", "AV2"]})["job_id"]
    for delay in (60, 30):
        task = store.claim("worker")
        store.tick(task, "downloading", progress=(10, 80, "yutto"))
        store.finish(task, "retry_wait", Failure("NETWORK_TIMEOUT", retry_after_sec=delay))
    path = f"/api/jobs/{jid}"
    items = (await api.get(path)).json()["data"]["items"]
    summary = (await api.get(path + "?detail=summary&limit=1")).json()["data"]
    assert summary["status"] == "retry_wait"
    assert summary["next_retry"] == min(i["next_retry"] for i in items) > time.time()
    assert (summary["downloaded_bytes"], summary["estimated_bytes"]) == (20, 160)
    assert (await api.post(path + "/retry_failed")).status_code == 409


async def test_retry_mixed_terminal_job(api, store):
    jid = store.submit({"inputs": ["AV1", "AV2", "AV3"]})["job_id"]
    path = f"/api/jobs/{jid}"
    store.finish(store.claim("worker"), "completed")
    task = store.claim("worker")
    store.tick(task, "downloading", progress=(50, 150, "yutto"))
    store.finish(task, "failed", Failure("NETWORK_TIMEOUT"))
    store.control(jid, "cancel")
    before = (await api.get(path)).json()["data"]
    assert before["counts"] == {"completed": 1, "failed": 1, "cancelled": 1}
    assert before["progress_percent"] == 100
    failed = before["items"][1]
    assert failed["error"]["failed_stage"] == "downloading"
    assert (failed["downloaded_bytes"], failed["estimated_bytes"]) == (50, 150)
    retry = path + "/retry_failed"
    stale = {"expected": {"failed": 1, "cancelled": 0}}
    assert (await api.post(retry, json=stale)).status_code == 409
    expected = {"failed": 1, "cancelled": 1}
    responses = await asyncio.gather(*(api.post(retry, json={"expected": expected}) for _ in range(2)))
    assert sorted(r.status_code for r in responses) == [200, 409]
    receipt = next(r.json()["data"] for r in responses if r.status_code == 200)
    assert receipt["affected"] == expected
    after = (await api.get(path)).json()["data"]
    assert after["counts"] == {"completed": 1, "queued": 2}
    assert after["items"][0] == before["items"][0]
    assert all(i["error"] is None for i in after["items"])


async def test_api(api, client):
    for path in ("health", "settings", "auth/status", "presets", "library?limit=1"):
        assert (await api.get("/api/" + path)).json()["ok"]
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
    start = await api.post("/api/auth/qr/start", json={})
    assert "private" not in start.text
    data = start.json()["data"]
    assert data["qrcode_key"] == data["session_id"]
    assert data["svg"].startswith("<svg") and "https://" not in data["svg"]
    assert data["qr_data_url"].startswith("data:image/png")
    body = {"session_id": data["session_id"]}
    for status in ("waiting", "scanned", "authenticated"):
        reply = await api.post("/api/auth/qr/poll", json=body)
        assert reply.json()["data"]["status"] == status and "private" not in reply.text
        assert reply.json()["data"]["message"]
        body = {"qrcode_key": data["qrcode_key"]}
    assert (await api.get("/api/auth/status")).json()["data"]["logged_in"]
    assert (await api.post("/api/auth/qr/poll", json=body)).status_code == 400
    assert not (await api.post("/api/auth/logout")).json()["data"]["authenticated"]


async def test_console_inspect(api, client, monkeypatch):
    info = {
        "bvid": "BV1xx411c7mD",
        "owner": {"name": "demo"},
        "title": "video",
        "pubdate": 1700000000,
        "pic": "https://i0.hdslb.com/example.jpg",
        "pages": [{"cid": 1, "part": "first", "duration": 33}, {"cid": 2, "part": "second"}],
    }
    remote = client.remote()
    monkeypatch.setattr(remote, "video_info", lambda value: (info, ""))
    monkeypatch.setattr(remote, "formats", lambda media: {"tracks": [], "available_qualities": [80]})
    monkeypatch.setattr(remote, "languages", lambda media: [])
    data = (await api.post("/api/inspect", json={"input": "AV1"})).json()["data"]
    assert data["pages"][1]["part"] == "second" and data["cover"] == info["pic"]
    assert data["available_qualities"] == [80] and data["p_index"] == 1
    with pytest.raises(Failure):
        client.inspect("AV1")


async def test_console_info(api, tmp_path):
    boot = (await api.get("/api/bootstrap")).json()["data"]
    assert boot["csrf_token"] == boot["token"] == api.headers["X-Kilidown-Token"]
    assert boot["version"] and boot["features"]["sse"]
    settings = (await api.get("/api/settings")).json()["data"]
    assert settings["home"] == boot["home"] == str(tmp_path / "home")
    assert settings["roots"]["default"] == boot["default_root"]
    assert settings["isolation"] and settings["engines"]["yutto"]
    assert (await api.put("/api/settings", json={})).status_code == 405
    health = (await api.get("/api/health")).json()["data"]
    assert health["sqlite_version"] == settings["sqlite_version"]
    assert health["worker_state"] == "idle" and isinstance(health["ffmpeg_available"], bool)


@pytest.mark.parametrize(
    ("fmt", "content"),
    [
        ("json", '{"items":["AV1","AV2"]}'),
        ("yaml", "inputs:\n  - AV1\n  - AV2"),
        ("jsonl", '"AV1"\n{"input":"AV2"}'),
    ],
)
async def test_console_batch(api, store, fmt, content):
    body = {"format": fmt, "content": content}
    result = (await api.post("/api/batch/validate", json=body)).json()["data"]
    assert result["accepted_inputs"] == 2 and result["source_kinds"] == ["single"]
    assert result["max_items"] == 1000 and not store.recent()
    result = (await api.post("/api/batch/submit", json=body)).json()["data"]
    assert result["job_id"] and result["status"] == "queued"


async def test_console_batch_errors(api, store):
    for body in [
        {"format": "json", "content": '{"items":["AV1"],"items":["AV2"]}'},
        {"format": "yaml", "content": "items: [&a AV1, *a]"},
        {"format": "jsonl"},
        {"format": "json", "content": "[]", "manifest": {"items": ["AV1"]}},
    ]:
        assert (await api.post("/api/batch/submit", json=body)).status_code == 400
    body = {"format": "json", "content": '["AV1"]'.ljust(web.MAX_FILE)}
    assert (await api.post("/api/batch/validate", json=body)).status_code == 200
    body["content"] += " "
    assert (await api.post("/api/batch/submit", json=body)).status_code == 413
    assert not store.recent()


async def test_console_job(api, store):
    body = {
        "inputs": ["AV1"],
        "preset": "audio_podcast",
        "engine": "yt_dlp",
        "assets": {
            "cover": "webp",
            "subtitles": "none",
            "danmaku": "both",
            "metadata_json": True,
            "nfo": False,
        },
        "audio_format": "m4a",
        "audio_policy": "copy",
        "dry_run": True,
    }
    simple = (await api.post("/api/jobs", json=body)).json()["data"]
    assert simple["status"] == "dry_run" and simple["accepted_inputs"] == 1
    assert simple["effective"]["format"] == {"audio_codec": "aac", "audio_policy": "copy"}
    body.update(
        expand="parts", parts=[1, 3], max_items=4, since_pubdate="2026-01-01", keyword_filter="test"
    )
    preview = (await api.post("/api/jobs", json=body)).json()["data"]
    assert preview["source_kinds"] == ["parts"] and preview["max_items"] == 4
    assert not store.recent()
    body["dry_run"] = False
    jid = (await api.post("/api/jobs", json=body)).json()["data"]["job_id"]
    spec = json.loads(store.one("SELECT spec FROM jobs WHERE job_id=?", (jid,))["spec"])["batch"][0]
    assert spec["origin"]["parts"] == [1, 3] and spec["options"]["assets"] == body["assets"]
    assert spec["since"] == body["since_pubdate"] and spec["keyword"] == "test"
    assert spec["options"]["engine"] == "yt_dlp"
    assert (await api.post("/api/jobs", json={**body, "max_items": 1})).status_code == 400
    collection = {"inputs": ["https://space.bilibili.com/123/video"], "dry_run": True}
    assert (await api.post("/api/jobs", json=collection)).json()["data"]["source_kinds"] == ["up"]


async def test_console_pagination(api, client, monkeypatch):
    for value in ("AV1", "AV2"):
        await api.post("/api/jobs", json={"inputs": [value]})
    path = "/api/jobs?status=queued&limit=1&offset="
    first, second = [(await api.get(path + str(i))).json()["data"] for i in (0, 1)]
    assert first["total"] == 2 and first["next_cursor"] == 1 and second["next_cursor"] is None
    assert first["jobs"][0]["job_id"] != second["jobs"][0]["job_id"]
    monkeypatch.setattr(client, "library", lambda **params: params)
    for key in ("cursor", "offset"):
        data = (await api.get(f"/api/library?query=demo&limit=10&{key}=10")).json()["data"]
        assert data == {"query": "demo", "limit": 10, "offset": 10}
    assert (await api.get("/api/library?offset=1&cursor=2")).status_code == 400


async def test_console_presets(api):
    path = "/api/presets"
    body = {
        "name": "demo",
        "base": "archive_1080p",
        "root_id": "default",
        "engine": "yutto",
        "naming_template": "{title}",
        "assets": {"cover": "jpg"},
        "format": {},
    }
    assert (await api.post(path, json=body)).json()["data"]["preset_id"] == "demo"
    assert (await api.post(path, json=body)).status_code == 409
    assert (await api.put(path + "/other", json=body)).status_code == 400
    assert (await api.put(path + "/other", json={**body, "name": "other"})).status_code == 404
    body["engine"] = "yt_dlp"
    assert (await api.put(path + "/demo", json=body)).json()["data"]["engine"] == "yt_dlp"
    assert (await api.get(path + "/demo")).json()["data"]["engine"] == "yt_dlp"
    assert (await api.put(path + "/archive_4k", json={"name": "archive_4k"})).status_code == 409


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
