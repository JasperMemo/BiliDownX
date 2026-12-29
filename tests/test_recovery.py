import json
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest

from kilidown.adapters.bilibili import Bili
from kilidown.adapters.storage.sqlite_store import Store
from kilidown.core.spawner import FileLock
from kilidown.core.worker import Worker
from kilidown.domain import Failure
from kilidown.schemas import Request


def test_signing_cache_and_single_refresh(store, monkeypatch):
    client = Bili(store)
    calls = []

    def nav():
        calls.append(1)
        return {
            "wbi_img": {
                "img_url": "https://i0.hdslb.com/bfs/wbi/" + "a" * 32 + ".png",
                "sub_url": "https://i0.hdslb.com/bfs/wbi/" + "B" * 32 + ".png",
            }
        }

    monkeypatch.setattr(client, "nav", nav)
    with ThreadPoolExecutor(4) as pool:
        values = list(pool.map(lambda _: client.key(), range(4)))
    assert len(set(values)) == 1 and len(calls) == 1
    assert Bili(Store()).key() == values[0]
    requests = []

    def submit(url, params):
        requests.append(params)
        if len(requests) == 1:
            raise Failure("WBI_SIGN_FAILED")
        return {"ok": True}

    monkeypatch.setattr(client, "json", submit)
    assert client.signed("/test", {"bvid": "BV1xx411c7mD", "cid": 5}) == {"ok": True}
    assert len(calls) == 2 and len(requests) == 2
    assert all(len(p["w_rid"]) == 32 and p["bvid"] == "BV1xx411c7mD" for p in requests)


def test_direct_and_secret_scope(store, monkeypatch):
    monkeypatch.setattr(store, "pace", lambda: None)
    hits = []

    class Mock:
        def get(self, url, **kwargs):
            hits.append((url, kwargs))
            return SimpleNamespace(status_code=200, content=b"abc", json=lambda: {"code": 0, "data": {}})

    b = Bili(store, {"SESSDATA": "synthetic"}, session=Mock())
    b.nav()
    b.request("//i0.hdslb.com/pic.jpg", binary=True)
    assert "Cookie" in hits[0][1]["headers"]
    assert "Cookie" not in hits[1][1]["headers"]
    assert hits[1][1]["allow_redirects"] is False
    assert Bili(store).http.trust_env is False


def test_real_worker_subprocess_control(store):
    job = store.submit({"inputs": ["AV1"]}, generation="dummy-expired")
    proc = subprocess.Popen(
        [sys.executable, "-I", "-m", "kilidown", "worker", "run", "--idle-exit-sec", "1", "--json"],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    try:
        for _ in range(100):
            if store.status(job["job_id"])["status"] == "failed":
                break
            time.sleep(0.05)
        assert store.status(job["job_id"])["items"][0]["error"]["code"] == "ERR_AUTH_EXPIRED"
        assert not Worker().run(0)
        # Submit while the previous worker is in its idle-exit window.
        late = store.submit({"inputs": ["AV2"]}, generation="dummy-expired")
        stdout, stderr = proc.communicate(timeout=10)
        assert proc.returncode == 0, (stdout, stderr)
        assert json.loads(stdout)["data"]["started"]
        assert store.status(late["job_id"])["status"] == "failed"
        with FileLock("worker.lock"):
            pass
    finally:
        if proc.poll() is None:
            proc.terminate()
            proc.wait()


def test_active_lease_cannot_commit_after_time_expiry(store):
    store.submit({"inputs": ["AV1"]})
    t = store.claim("one")
    with store.tx() as c:
        c.execute("UPDATE job_inputs SET lease_expires=0")
    for action in (
        lambda: store.tick(t),
        lambda: store.resolved(t, "a", "b", {}),
        lambda: store.finish(t, "completed"),
    ):
        with pytest.raises(Failure, match="Expired"):
            action()


def test_transfer_progress_and_replay(client):
    j = client.request(Request(inputs=["AV1"], idempotency_key="sample"))
    t = client.store.claim("worker")
    client.store.tick(t, "downloading", progress=(50, 200, "yt_dlp"))
    report = client.status(j["job_id"], detail="items")
    assert report["downloaded_bytes"] == 50 and report["progress_percent"] == 25
    assert report["items"][0]["engine"] == "yt_dlp"
    assert client.request(Request(inputs=["AV1"], idempotency_key="sample"))["job_id"] == j["job_id"]


def test_wrong_account_does_not_run(client):
    j = client.request(Request(inputs=["AV1"]))
    client.vault.logout()
    assert Worker(client.store, client.vault).run(0)
    assert client.status(j["job_id"])["errors"][0]["code"] == "ERR_AUTH_EXPIRED"


def test_no_4k_entitlement_is_not_a_success(client, media, monkeypatch):
    client.vault.save({"cookies": {"SESSDATA": "synthetic"}}, "guest")
    session = SimpleNamespace(
        resolve=lambda x: media, formats=lambda m: {"available_qualities": [80], "tracks": []}
    )
    monkeypatch.setattr(Worker, "session", lambda self, auth: session)
    j = client.request(Request(inputs=[media.url], preset="archive_4k"))
    Worker(client.store, client.vault).run(0)
    status = client.status(j["job_id"])
    assert status["status"] == "failed" and status["errors"][0]["code"] == "ERR_QUALITY_UNAVAILABLE"
    assert not client.library()["entries"]


async def test_cancel_wait_keeps_job(client):
    import anyio
    from mcp import Client as MCPClient

    from kilidown.entrypoints.mcp import build

    async with MCPClient(build(client)) as mcp:
        with anyio.move_on_after(0.5) as cancel:
            await mcp.call_tool(
                "download_media",
                {"input": "AV1", "wait_timeout_sec": 30, "idempotency_key": "abandoned"},
            )
        assert cancel.cancel_called
        assert client.status(idempotency_key="abandoned")["status"] == "queued"
