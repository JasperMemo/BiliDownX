import io
import subprocess
from pathlib import Path

import pytest
from PIL import Image

from kilidown.adapters import downloaders
from kilidown.adapters.postprocess import Sidecars, verified
from kilidown.core import repair
from kilidown.core.repair import repair_plan
from kilidown.core.worker import Worker
from kilidown.domain import Failure
from kilidown.schemas import Assets, Request


@pytest.fixture
def archive(client, media, monkeypatch):
    calls = []

    class Remote:
        def resolve(self, ref):
            calls.append("resolve")
            return media

        def formats(self, item):
            calls.append("formats")
            return {"tracks": []}

        def languages(self, item):
            calls.append("languages")
            return []

        def request(self, url, binary=False):
            calls.append(url)
            if url == media.cover:
                image = io.BytesIO()
                Image.new("RGB", (16, 16)).save(image, "PNG")
                return image.getvalue()
            assert "comment." in url
            return b'<i><d p="0.5,1,25,16777215,1,0,a,1">hello</d></i>'

    class Engine:
        def __init__(self, *args):
            calls.append("engine")

        def execute(self, item, work, *args):
            output = work / "media.mp4"
            output.write_bytes(b"synthetic video")
            calls.append(output.stat().st_size)
            return output

    monkeypatch.setattr(Worker, "session", lambda *_: Remote())
    monkeypatch.setattr(downloaders, "ENGINES", dict.fromkeys(downloaders.ENGINES, Engine))
    monkeypatch.setattr(downloaders, "checkpoint", lambda work, *args: work)
    monkeypatch.setattr(downloaders, "probe", lambda *args: {"width": 1280, "height": 720})
    assets = Assets(danmaku="both", subtitles=False, cover=False, metadata_json=False, nfo=False)
    job = client.request(Request(inputs=[media.url], assets=assets))
    Worker(client.store, client.vault).run(0)
    item = client.store.status(job["job_id"])["items"][0]
    assert item["status"] == "completed", item
    assert calls.count("engine") == 1
    paths = {a["format"]: Path(a["abs_path"]) for a in item["assets"]}
    paths["ass"].unlink()
    calls.clear()
    return item["archive_id"], paths, calls


def run(client, spec):
    job = client.store.submit(spec, generation=client.vault.session()["generation"])
    Worker(client.store, client.vault).run(0)
    return client.store.status(job["job_id"])["items"][0]


def test_local_only(client, archive, monkeypatch):
    aid, paths, calls = archive
    plan = repair_plan(client.store, aid)
    assert plan["preset_snapshot"]["assets"]["danmaku"] == "both"
    assert [i["action"] for i in plan["items"] if i["can_repair"]] == ["derive_local"]
    produce = Sidecars.produce

    def check(self, media, work, assets, missing, **kwargs):
        assert missing == {("danmaku", "ass")}
        return produce(self, media, work, assets, missing, **kwargs)

    monkeypatch.setattr(Sidecars, "produce", check)
    item = run(client, plan)
    assert item["status"] == "completed" and item["archive_id"] == aid, item
    assert all(verified(a) for a in item["assets"])
    assert "hello" in paths["ass"].read_text("utf8")
    assert calls.count("engine") == 0 and sum(x for x in calls if isinstance(x, int)) == 0
    assert calls == [] and item["downloaded_bytes"] is None


@pytest.mark.parametrize("change", ["missing_at_path", "hash_changed"])
def test_stop_on_primary_change(client, archive, change):
    aid, paths, calls = archive
    plan = repair_plan(client.store, aid)
    if change == "missing_at_path":
        paths["mp4"].unlink()
    else:
        paths["mp4"].write_bytes(b"X" * paths["mp4"].stat().st_size)
    item = run(client, plan)
    assert item["error"]["code"] == "ERR_VERIFY" and change in item["error"]["message"]
    assert not paths["ass"].exists() and not calls


def test_conflict(client, archive):
    aid, paths, calls = archive
    plan = repair_plan(client.store, aid)
    paths["ass"].write_bytes(b"keep")
    item = run(client, plan)
    assert item["error"]["code"] == "ERR_ALREADY_EXISTS"
    assert paths["ass"].read_bytes() == b"keep" and not calls


def test_unavailable_track(client, archive):
    aid, paths, calls = archive
    expected = [
        {"kind": "subtitle", "lang": "en", "format": "srt"},
        {"kind": "danmaku", "format": "ass"},
    ]
    plan = repair_plan(client.store, aid, expected)
    expected.clear()
    item = run(client, plan)
    assert item["status"] == "completed" and paths["ass"].exists(), item
    assert calls == ["languages"]
    assert item["warnings"] == [
        {"kind": "subtitle", "format": "srt", "lang": "en", "code": "SOURCE_UNAVAILABLE"}
    ]


def test_selection_and_drift(client, archive):
    aid, paths, calls = archive
    with pytest.raises(Failure):
        repair_plan(client.store, aid, [{"kind": "video", "format": "mp4"}])
    plan = repair_plan(client.store, aid)
    paths["xml"].unlink()
    assert run(client, plan)["error"]["code"] == "ERR_CONFLICT"
    assert not calls
    plan = repair_plan(client.store, aid, [{"kind": "danmaku", "format": "xml"}])
    assert run(client, plan)["status"] == "completed"
    assert paths["xml"].exists() and not paths["ass"].exists()
    assert len(calls) == 1 and "comment." in calls[0]


def test_cover_only(client, archive, media):
    aid, paths, calls = archive
    spec = repair_plan(client.store, aid, [{"kind": "cover", "format": "webp"}])
    item = run(client, spec)
    assert item["status"] == "completed", item
    assert calls == ["resolve", media.cover] and not paths["ass"].exists()
    assert verified(next(a for a in item["assets"] if a["kind"] == "cover"))


@pytest.mark.parametrize("change", [False, True])
def test_replay_checks_primary(client, archive, monkeypatch, change):
    aid, paths, calls = archive
    store = client.store
    store.submit(repair_plan(store, aid), generation=client.vault.session()["generation"])
    worker = Worker(store, client.vault)
    task = store.claim(worker.owner)
    with monkeypatch.context() as patch:
        patch.setattr(repair, "commit", lambda *_: None)
        worker.execute(task)
    task.update(store.one("SELECT * FROM publications WHERE input_id=?", (task["input_id"],)))
    assert task["phase"] == "publishing"
    if change:
        paths["mp4"].unlink()
    worker.process(task)
    item = store.status(task["job_id"])["items"][0]
    assert item["status"] == ("failed" if change else "completed")
    assert paths["ass"].exists() != change and not calls


def test_component():
    path = Path(__file__).resolve().parents[1] / "web/features/repair/repair.test.mjs"
    subprocess.run(["node", str(path)], check=True, timeout=15)
