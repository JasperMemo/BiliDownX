"""Phase 1 uses recorded-shape, synthetic API pages only."""

import json
import subprocess
import sys
from dataclasses import replace

import pytest
from pydantic import ValidationError

from kilidown.adapters.bilibili.collections import expand
from kilidown.core.batch import Manifest, Selection, load_manifest, parse_parts, plan, source
from kilidown.core.worker import Worker
from kilidown.domain import Failure

BVID = "BV1xx411c7mD"
OTHER = "BV1Q827zBE42"
SPACE = "https://space.bilibili.com/123"
SERIES = SPACE + "/lists/42?type=series"
SEASON = SPACE + "/lists/43?type=season"
FAV = SPACE + "/favlist?fid=77"
LATER = "https://www.bilibili.com/list/watchlater/"


def cli(*args, code=0):
    p = subprocess.run(
        [sys.executable, "-I", "-m", "kilidown", "batch", *args, "--json"],
        capture_output=True,
        check=False,
        timeout=12,
    )
    assert p.returncode == code, (p.stdout, p.stderr)
    return json.loads(p.stdout)


def test_parsers_and_limits():
    assert parse_parts("1,2,4-6,5") == [1, 2, 4, 5, 6]
    assert parse_parts([3, 2, 1]) == [1, 2, 3]
    assert source(SEASON) == {"kind": "season", "mid": 123, "season_id": 43}
    assert source(FAV) == {"kind": "favorite", "media_id": 77}
    assert source(SERIES) == {"kind": "series", "mid": 123, "series_id": 42}
    assert source(SPACE + "/video")["kind"] == "up"
    assert source(LATER)["kind"] == "toview"
    assert source(BVID, "ugc_season")["kind"] == "ugc_season"
    for s in ["1,0", "-1", "4-2", "1-1001", "1:2", "1,,3", "1-"]:
        with pytest.raises(Failure):
            parse_parts(s)
    for link in (
        "https://example.com",
        "https://space.bilibili.com@localhost/123",
        SPACE + "/lists/1?type=bad",
        FAV + "&fid=1",
        "file:///x",
        "https://127.0.0.1/1",
    ):
        with pytest.raises(Failure):
            source(link)
    with pytest.raises(Failure):
        source(BVID + "?p=2", "parts", "1-3")
    with pytest.raises(ValidationError):
        Manifest(items=["AV1"] * 501)
    with pytest.raises(Failure):
        plan(Manifest(items=["AV1", "AV1"]))
    with pytest.raises(Failure):
        plan(Manifest(items=[BVID]), Selection(parts="1-3"), 2)


@pytest.mark.parametrize("ext", ["json", "yml", "yaml", "jsonl"])
def test_manifest_cli_local(tmp_path, ext, client):
    path = tmp_path / ("course." + ext)
    if ext == "json":
        path.write_text(json.dumps({"items": [{"input": BVID, "parts": "1-2"}, SEASON]}))
    elif ext == "jsonl":
        path.write_text(json.dumps({"input": BVID, "parts": [1, 2]}) + "\n" + json.dumps(SEASON))
    else:
        path.write_text(f"items:\n  - input: {BVID}\n    parts: '1-2'\n  - {SEASON}\n")
    assert cli("validate", "--manifest", str(path))["data"]["source_kinds"] == ["parts", "season"]
    dry = cli("submit", "--manifest", str(path), "--dry-run")["data"]
    assert dry["accepted_inputs"] == 2 and not dry["resolution_complete"]
    assert not client.store.recent()


def test_manifest_scope_and_priorities(tmp_path):
    f = tmp_path / "list.yaml"
    f.write_text(
        f"defaults:\n  preset: archive_4k\n  assets:\n    cover: webp\nitems:\n  - input: {BVID}\n    parts: 1-4\n    assets:\n      danmaku: both\n"
    )
    snap = plan(load_manifest(f), Selection(engine="yt_dlp", assets={"nfo": False}))
    options = snap["batch"][0]["options"]
    assert options["preset"] == "archive_4k" and options["engine"] == "yt_dlp"
    assert options["assets"]["cover"] == "webp" and options["assets"]["danmaku"] == "both"
    assert not options["assets"]["nfo"]
    cli("validate", "AV1", "--manifest", str(f), code=2)
    cli("validate", "--stdin", "--manifest", str(f), code=2)
    for bad in (
        "items: !!python/object/apply:os.system [not_allowed]",
        "items: &evil [*evil]",
        "items: [AV1]\nitems: [AV2]",
        "items: [AV1]\nunknown: true",
        "items: [{input: AV1, output_root: 'C:/forbidden'}]",
        "items: " + ("[" * 20) + ("]" * 20),
    ):
        f.write_text(bad)
        with pytest.raises((Failure, ValueError)):
            load_manifest(f)
    f.write_text("x" * (2 * 1024**2 + 1))
    with pytest.raises(Failure):
        load_manifest(f)


class Fake:
    def __init__(self):
        self.cookies = {"SESSDATA": "fixture"}
        self.calls = []

    def video_info(self, ref):
        self.calls.append(ref)
        return {
            "bvid": BVID,
            "title": "Example",
            "pubdate": 1700000000,
            "pages": [{"cid": 100 + n, "part": str(n)} for n in range(1, 8)],
            "ugc_season": {
                "title": "Demo",
                "sections": [{"episodes": [{"bvid": BVID}, {"bvid": OTHER}]}],
            },
        }, None

    def signed(self, url, params):
        return self.json(url, params)

    def json(self, url, params):
        self.calls.append((url, params))
        n = params.get("pn", params.get("page_num"))
        assert n in [1, 2]
        records = [
            {"bvid": BVID if n == 1 else OTHER, "type": 2, "title": f"video{n}", "created": 1700000000}
        ]
        return {
            "list": {"vlist": records} if "/space/wbi/" in url else records,
            "medias": records,
            "archives": records,
            "has_more": n == 1,
            "meta": {"name": "course"},
        }


@pytest.mark.parametrize(
    ("url", "endpoint"),
    [
        (FAV, "fav/resource/list"),
        (SERIES, "series/archives"),
        (SEASON, "seasons_archives_list"),
        (SPACE, "space/wbi/arc/search"),
        (LATER, "history/toview/web"),
    ],
)
def test_paginated_and_filtered_sources(url, endpoint):
    fake = Fake()
    ticks = []
    spec = plan(Manifest(items=[url]), Selection(keyword_filter="VIDEO2", since_pubdate="2020-01-01"))
    children = expand(fake, spec, ticks.append)
    assert len(children) == 1 and children[0]["ref"] == OTHER
    assert len(fake.calls) == 2 and all(endpoint in path for path, _ in fake.calls)
    assert ticks == ["expanding"] * 2


def test_ugc_season_and_frozen_parts():
    fake = Fake()
    tasks = expand(fake, plan(Manifest(items=[{"input": BVID, "expand": "ugc_season"}])), lambda _: None)
    assert [t["ref"] for t in tasks] == [BVID, OTHER]
    spec = plan(Manifest(items=[{"input": BVID, "parts": "1,3-4"}]))
    assert [i["cid"] for i in expand(fake, spec, lambda _: None)] == [101, 103, 104]
    with pytest.raises(Failure):
        expand(fake, plan(Manifest(items=[{"input": BVID, "parts": "8"}])), lambda _: None)


def test_expansion_transaction_and_control(client):
    fake = Fake()
    job = client.batch(Manifest(items=[SEASON, {"input": BVID, "parts": "2-5"}]), key="same")
    assert job["accepted_inputs"] == 2 and job["status"] == "queued" and not fake.calls
    store = client.store
    t = store.claim("w")
    refs = expand(fake, t["spec"], lambda _: None)
    assert store.one("select count(*) n from job_inputs")["n"] == 1
    store.control(job["job_id"], "pause")
    store.expand(t, refs)
    assert store.claim("w") is None
    assert store.status(job["job_id"])["counts"] == {"paused": 6}
    store.control(job["job_id"], "resume")
    assert (
        client.batch(Manifest(items=[SEASON, {"input": BVID, "parts": "2-5"}]), key="same")["job_id"]
        == job["job_id"]
    )
    status = client.status(job["job_id"], detail="items", limit=2, cursor=2)
    assert status["total"] == 6 and status["accepted_inputs"] == 2
    assert status["next_cursor"] == 4 and [i["pos"] for i in status["items"]] == [2, 3]
    with pytest.raises(Failure):
        store.expand(t, refs)


def test_atomic_failure_no_partial_work(client, monkeypatch):
    fake = Fake()
    monkeypatch.setattr(Worker, "session", lambda self, auth: fake)
    job = client.batch(Manifest(items=[SEASON], max_items=1))
    Worker(client.store, client.vault).run(0)
    assert client.status(job["job_id"])["status"] == "failed"
    assert not client.store.rows("select * from job_items")
    assert client.store.one("select source from job_inputs")["source"] == "@expand"
    second = client.batch(Manifest(items=[OTHER]))
    claimed = client.store.claim("w")
    client.store.control(second["job_id"], "cancel")
    with pytest.raises(Failure, match="CANCELLED"):
        client.store.expand(claimed, [{"ref": OTHER}])


def test_repeated_page_and_anonymous_later():
    fake = Fake()
    fake.cookies = {}
    with pytest.raises(Failure, match="AUTH_REQUIRED"):
        expand(fake, plan(Manifest(items=[LATER])), lambda _: None)
    fake.json = lambda *a: {"medias": [{"bvid": OTHER}], "has_more": True}
    with pytest.raises(Failure, match="repeated"):
        expand(fake, plan(Manifest(items=[FAV])), lambda _: None)


def test_end_to_end_course(client, monkeypatch, media):
    class Course(Fake):
        def resolve(self, ref):
            ix = int(ref.split("?p=")[1])
            return replace(media, cid=100 + ix, p_index=ix)

        def languages(self, m):
            return [{"lan": "zh-CN", "subtitle_url": "fixture"}]

        def request(self, url):
            return {"body": [{"from": 0, "to": 1, "content": "caption"}]}

    fake = Course()
    monkeypatch.setattr(Worker, "session", lambda self, auth: fake)
    manifest = Manifest(
        items=[{"input": BVID, "parts": "2-4", "preset": "ai_transcript", "assets": {"cover": False}}]
    )
    job = client.batch(manifest)
    Worker(client.store, client.vault).run(0)
    outcome = client.status(job["job_id"], detail="assets")
    assert outcome["counts"] == {"completed": 3}, outcome
    assert [i["media"]["cid"] for i in outcome["items"]] == [102, 103, 104]
    assert client.library()["total"] == 3
    assert all(any(a["format"] == "srt" for a in i["assets"]) for i in outcome["items"])


def test_large_bound_and_paging(client):
    class Many(Fake):
        def video_info(self, ref):
            return {
                "bvid": BVID,
                "title": "Test",
                "pubdate": 1700000000,
                "pages": [{"cid": n} for n in range(1, 1001)],
            }, None

    manifest = Manifest(items=[{"input": BVID, "parts": "all"}])
    job = client.batch(manifest)
    task = client.store.claim("test")
    children = expand(Many(), task["spec"], lambda _: None)
    assert len(children) == 1000
    client.store.expand(task, children)
    page = client.status(job["job_id"], detail="items", cursor=990, limit=10)
    assert len(page["items"]) == 10 and page["next_cursor"] is None
    assert page["accepted_inputs"] == 1 and page["counts"] == {"queued": 1000}
    assert page["items"][-1]["pos"] == 999


def test_pause_interrupts_unpublished_enumeration(client, monkeypatch):
    job = client.batch(Manifest(items=[SERIES]))

    class PauseAfterOne(Fake):
        def json(self, url, params):
            client.store.control(job["job_id"], "pause")
            return super().json(url, params)

    fake = PauseAfterOne()
    monkeypatch.setattr(Worker, "session", lambda self, auth: fake)
    Worker(client.store, client.vault).run(0)
    assert len(fake.calls) == 1
    assert client.status(job["job_id"])["status"] == "paused"
    assert not client.store.rows("SELECT * FROM job_items")
    assert client.store.control(job["job_id"], "resume")["status"] == "queued"


def test_shared_cooldown_during_expansion(client, monkeypatch):
    job = client.batch(Manifest(items=[SEASON]))

    class Blocked(Fake):
        def json(self, url, params):
            if self.calls:
                raise client.store.hit("RISK_CONTROL_352")
            return super().json(url, params)

    monkeypatch.setattr(Worker, "session", lambda self, auth: Blocked())
    worker = Worker(client.store, client.vault)
    worker.process(client.store.claim(worker.owner))
    result = client.status(job["job_id"])
    assert result["status"] == "retry_wait" and result["rate_limit_state"] == "circuit_open"
    assert not client.store.rows("SELECT * FROM job_items")
    assert client.store.claim("second") is None


async def test_structured_mcp(client):
    from mcp import Client as MCP

    from kilidown.entrypoints.mcp import build

    async with MCP(build(client)) as conn:
        r = await conn.call_tool(
            "submit_batch_download", {"inputs": [BVID], "parts": [1, 3], "dry_run": True}
        )
        assert not r.is_error and r.structured_content["source_kinds"] == ["parts"]
        r = await conn.call_tool(
            "submit_batch_download", {"inputs": [BVID], "manifest_path": "C:/unknown"}
        )
        assert r.is_error
