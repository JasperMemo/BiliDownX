import asyncio
import json
from pathlib import Path
from unittest.mock import Mock

import httpx
import pytest
import test_f2_repair

from kilidown.core.template import root_for
from kilidown.domain import Failure
from kilidown.entrypoints.desktop import DesktopApp
from kilidown.entrypoints.web import create_app

archive = test_f2_repair.archive
ORIGIN = "http://127.0.0.1:41001"
WRITES = (
    "explore",
    "basket/edit",
    "basket/preview",
    "basket/submit",
    "library/locate",
    "library/repair",
    "tracks/plan",
)


@pytest.fixture
async def api(client):
    app = create_app(client)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=ORIGIN) as http:
        http.headers["X-Kilidown-Token"] = app.state.token
        yield http


@pytest.fixture
def remote(client, media, monkeypatch):
    fake = Mock(spec_set=["resolve", "video_info", "media_from_info", "formats", "languages", "signed"])
    fake.resolve.return_value = fake.media_from_info.return_value = media
    fake.video_info.return_value = (
        {
            "bvid": media.bvid,
            "title": "SESSDATA=secret",
            "owner": {"mid": 42},
            "pages": [{"cid": 1}, {"cid": media.cid, "part": "P2"}],
            "play_url": "https://secret",
        },
        2,
    )
    fake.languages.return_value = []
    fake.formats.return_value = {
        "tracks": [
            {"type": "video", "id": 80, "codecs": "avc1", "height": 1080, "baseUrl": "https://secret"},
            {"type": "audio", "id": 30280, "codecs": "mp4a", "cookie": "secret"},
        ]
    }
    monkeypatch.setattr(client, "remote", lambda: fake)
    return fake


async def post(api, path, body, status=200):
    response = await api.post("/api/" + path, json=body)
    assert response.status_code == status, response.text
    assert "secret" not in response.text
    return response.json()["data" if status == 200 else "error"]


async def test_boundaries(api):
    for path in WRITES:
        await post(api, path, {"snapshot": {"url": "https://secret"}}, 400)
    await post(api, "explore", {"input": "https://secret/video.m4s"}, 400)
    await post(api, "basket/edit", {"action": "undo", "revision": True}, 400)
    await post(
        api,
        "basket/edit",
        {
            "revision": 0,
            "action": "apply_defaults",
            "defaults": {"naming_template": "D:/outside"},
        },
        400,
    )
    await post(api, "basket/preview?root=D:/outside", {"revision": 0}, 400)
    del api.headers["X-Kilidown-Token"]
    for path in WRITES:
        await post(api, path, {}, 403)


async def test_sidecar():
    app = DesktopApp(41001, "session")
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=ORIGIN) as http:
        assert (await http.get("/api/basket")).status_code == 403
        http.headers.update({"Origin": ORIGIN, "X-Kilidown-Session": "session"})
        assert (await http.get("/api/basket")).status_code == 200
        for path in WRITES:
            await post(http, path, {}, 403)
        http.headers["X-Kilidown-Token"] = app.web.state.token
        for path in WRITES:
            await post(http, path, {}, 400)
        for path in ("basket", "basket/delete", "tracks/raw", "library/move", "explore/more"):
            await post(http, path, {}, 403)


async def test_explore(api, remote, media, store):
    single = await post(api, "explore", {"input": media.url})
    assert single["current"]["cid"] == media.cid and single["up"]["mid"] == 42
    row = {"bvid": media.bvid, "title": "Lesson 1"}
    page = {"list": {"vlist": [row]}, "has_more": True}
    remote.signed.side_effect = [
        page,
        page,
        Failure("NETWORK_TIMEOUT", "token=secret"),
        {"list": {"vlist": []}, "has_more": False},
    ]
    first = await post(api, "explore", {"mid": 42, "page": 1})
    view = {"mid": 42, "view_id": first["view_id"]}
    assert first["items"][0]["title"] == row["title"] and first["next_page"] == 2
    assert (await post(api, "explore", view | {"keyword": "absent"}))["state"] == "empty"
    for number in (1, 101):
        await post(api, "explore", view | {"page": number}, 400)
    assert remote.signed.call_count == 1
    for code in ("ERR_VERIFY", "ERR_NETWORK_TIMEOUT"):
        error = await post(api, "explore", view | {"page": 2}, 400)
        assert error["code"] == code
    assert (await post(api, "explore", {"mid": 1}))["state"] == "empty"
    store.hit("RATE_LIMITED_412")
    assert (await post(api, "explore", {"mid": 1}, 429))["retry_after_sec"] > 0
    await post(api, "basket/preview", {"revision": 0}, 429)
    assert remote.signed.call_count == 4 and not store.rows("SELECT * FROM jobs")


async def test_page_limit(api, remote):
    remote.signed.side_effect = [
        {"list": {"vlist": [{"bvid": f"BV1{number:09d}"}]}, "has_more": True} for number in range(100)
    ]
    view = {"mid": 42}
    for page in range(1, 101):
        result = await post(api, "explore", view | {"page": page})
        view["view_id"] = result["view_id"]
    assert result["limited"] and result["next_page"] is None
    assert len(result["items"]) == remote.signed.call_count == 100


async def test_basket(api, remote, media, store):
    assert (await api.get("/api/basket")).json()["data"]["revision"] == 0
    source = {"kind": "up", "mid": 42}
    item = {"ref": media.bvid, "p": 2, "source": source}
    add = {"revision": 0, "action": "add", "items": [item]}
    assert (await post(api, "basket/edit", add))["revision"] == 1
    await post(api, "basket/edit", add, 409)
    await post(api, "basket/preview", {"revision": 0}, 409)
    await post(api, "basket/edit", {"action": "remove_source", "revision": 1, "source": source})
    await post(api, "basket/edit", {"action": "undo", "revision": 2})
    await post(
        api,
        "basket/edit",
        {
            "action": "apply_defaults",
            "revision": 3,
            "defaults": {"preset": "archive_1080p"},
        },
    )
    plan = await post(api, "basket/preview", {"revision": 4})
    assert plan["counts"] == {"download": 1} and "options_json" not in plan["targets"][0]
    assert not store.rows("SELECT * FROM jobs")
    submit = {"revision": 4, "plan_digest": plan["plan_digest"], "idempotency_key": "click"}
    await post(api, "basket/submit", submit | {"plan_digest": "0" * 64}, 409)
    await post(api, "basket/submit", submit | {"snapshot": plan}, 400)
    receipts = await asyncio.gather(*(post(api, "basket/submit", submit) for _ in range(2)))
    assert receipts[0] == receipts[1]
    remote.resolve.side_effect = AssertionError("retry should use the durable snapshot")
    assert await post(api, "basket/submit", submit) == receipts[0]
    assert len(store.rows("SELECT * FROM jobs")) == 1


async def test_reconcile_after_enqueue(api, client, remote, media, store, monkeypatch):
    item = {"ref": media.bvid, "p": 2, "source": {"kind": "single"}}
    await post(api, "basket/edit", {"action": "add", "items": [item], "revision": 0})
    plan = await post(api, "basket/preview", {"revision": 1})
    submit = {"revision": 1, "plan_digest": plan["plan_digest"], "idempotency_key": "interrupted"}
    with monkeypatch.context() as patch:
        patch.setattr(client, "receipt", Mock(side_effect=OSError("secret")))
        await post(api, "basket/submit", submit, 500)
    original = store.recent()[0]["job_id"]
    remote.resolve.side_effect = AssertionError("unexpected resolution")
    receipt = await post(api, "basket/submit", submit)
    assert receipt["job_id"] == original and len(store.recent()) == 1


async def test_locate_and_repair(api, archive, store):
    archive_id, paths, _ = archive
    asset = store.one("SELECT * FROM downloaded_assets WHERE format='mp4'")
    paths["mp4"].rename(root_for() / "moved.mp4")
    identity = {"asset_id": asset["asset_id"]}
    for name in ("../outside", "D:/outside", "C:/outside", "https://secret"):
        await post(api, "library/locate", identity | {"candidates": [name]}, 400)
    location = await post(api, "library/locate", identity | {"candidates": ["moved.mp4"]})
    assert location["status"] == "matched" and "root" not in location
    await post(api, "library/locate", identity | {"relative_path": "D:/outside"}, 400)
    await post(api, "library/locate", identity | {"relative_path": "moved.mp4"})
    assert (
        Path(store.one("SELECT abs_path FROM downloaded_assets WHERE format='mp4'")["abs_path"])
        == root_for() / "moved.mp4"
    )
    request = {"archive_id": archive_id}
    plan = await post(api, "library/repair", request)
    assert plan["primary_verified"] and "preset_snapshot" not in plan
    await post(api, "library/repair", request | {"plan_digest": "0" * 64}, 409)
    request["plan_digest"] = plan["plan_digest"]
    receipt = await post(api, "library/repair", request)
    assert request.items() <= receipt.items()
    job = store.one("SELECT spec FROM jobs WHERE job_id=?", (receipt["job_id"],))
    assert json.loads(job["spec"])["mode"] == "repair"
    (root_for() / "moved.mp4").unlink()
    await post(api, "library/repair", request, 409)


async def test_tracks_from_inspection_only(api, media, remote, store, monkeypatch):
    body = {"bvid": media.bvid, "cid": media.cid, "constraints": {"codec": "AVC", "audio_id": 30280}}
    await post(api, "tracks/plan", body, 409)
    await post(api, "inspect", {"input": media.url})
    remote.reset_mock()
    monkeypatch.setattr(
        "kilidown.adapters.downloaders.probe", lambda *_: pytest.fail("unexpected probe")
    )
    plan = await post(api, "tracks/plan", body)
    assert plan["snapshot"]["strict"] and plan["snapshot"]["resume_fingerprint"]
    assert plan["audio"]["codec"] == "AAC" and len(plan["options"]) == 2
    await post(api, "tracks/plan", body | {"engine": "yutto"}, 409)
    await post(api, "tracks/plan", body | {"snapshot": plan["snapshot"]}, 400)
    await post(api, "tracks/plan", body | {"tracks": [{"url": "https://secret"}]}, 400)
    assert not remote.mock_calls and not store.rows("SELECT * FROM jobs")
