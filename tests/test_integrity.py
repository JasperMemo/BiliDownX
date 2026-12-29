"""Synthetic archive checks and late-writer regression tests. No upstream calls."""

import asyncio
import json
import os
import subprocess
import sys
from dataclasses import replace
from pathlib import Path

import pytest

from kilidown.adapters.downloaders import binary, probe
from kilidown.adapters.postprocess import commit, manifest, metadata
from kilidown.adapters.storage.sqlite_store import Store
from kilidown.core.spawner import FileLock
from kilidown.core.template import home, local_environment, render, root_for, units
from kilidown.domain import Failure


def pending(store, media, files, preset="archive_1080p"):
    store.submit({"inputs": [media.bvid]})
    t = store.claim("owner-1")
    store.resolved(t, "k", "archive-1", metadata(media))
    plan = manifest(
        media, {"root_id": "default", "preset": preset}, "archive-1", root_for() / "target", files, []
    )
    for phase in ("staged", "validated", "publishing"):
        store.publish(t, phase, plan)
    return t, plan


@pytest.fixture
def sidecar(store, media):
    src = root_for() / ".kilidown-tmp" / "src.json"
    src.parent.mkdir(parents=True)
    src.write_bytes(b'{"data":123}')
    t, plan = pending(store, media, [("metadata_json", "", src, {})])
    commit(store, t, plan)
    return Path(plan["entries"][0]["asset"]["abs_path"])


@pytest.mark.parametrize(
    ("change", "reason"),
    [(None, "MISSING"), (b"", "EMPTY"), (b"x", "SIZE_MISMATCH"), (b'{"data":999}', "HASH_MISMATCH")],
)
def test_diagnostics_and_no_mutation(client, sidecar, change, reason):
    before = client.store.rows("SELECT * FROM downloaded_assets")
    assert client.verify(incremental=True)["hashed"] == 1
    report = client.verify(incremental=True)
    assert report["valid"] and report["reused"] == 1 and report["hashed"] == 0
    if change is None:
        sidecar.unlink()
    else:
        sidecar.write_bytes(change)
    fail = client.verify(incremental=True)
    assert not fail["valid"] and fail["diagnostics"][0]["reason"] == reason
    assert fail["invalid_asset_ids"] == [before[0]["asset_id"]]
    assert client.store.rows("SELECT * FROM downloaded_assets") == before
    sidecar.write_bytes(b'{"data":123}')
    assert client.verify(incremental=True)["hashed"] == 1


def test_incremental_scope_and_expiration(client, sidecar, media):
    with pytest.raises(Failure) as exc:
        client.verify("missing")
    assert exc.value.code == "NOT_FOUND"
    assert client.verify(media.bvid)["checked"] == 1
    assert client.verify("archive-1", incremental=True)["reused"] == 1
    for expiry in (0, 10**12):
        with client.store.tx() as db:
            db.execute("UPDATE cache SET expiry=? WHERE name LIKE 'verify:%'", (expiry,))
        assert client.verify(incremental=True)["hashed"] == 1


def test_incremental_replacement_and_cli(client, sidecar):
    assert client.verify()["valid"]
    old = sidecar.stat()
    repl = sidecar.with_name("repl.json")
    repl.write_bytes(b'{"data":321}')
    os.utime(repl, ns=(old.st_atime_ns, old.st_mtime_ns))
    repl.replace(sidecar)
    result = subprocess.run(
        [
            sys.executable,
            "-B",
            "-I",
            "-m",
            "kilidown",
            "library",
            "verify",
            "archive-1",
            "--deep",
            "--incremental",
            "--json",
        ],
        capture_output=True,
        timeout=12,
        check=False,
    )
    data = json.loads(result.stdout)
    assert result.returncode == 55 and data["error"]["code"] == "ERR_VERIFY"
    assert data["data"]["diagnostics"][0]["reason"] == "HASH_MISMATCH"


@pytest.mark.parametrize("corrupt", [False, True])
def test_deep_packet_check(client, media, corrupt):
    src = root_for() / ".kilidown-tmp" / "sample.m4a"
    src.parent.mkdir(parents=True)
    if corrupt:
        src.write_bytes(b"not an audio file")
        info = {"audio_codec": "aac"}
    else:
        subprocess.run(
            [
                binary("ffmpeg"),
                "-loglevel",
                "error",
                "-nostdin",
                "-f",
                "lavfi",
                "-i",
                "anullsrc=d=1",
                "-c:a",
                "aac",
                str(src),
            ],
            check=True,
            timeout=10,
        )
        info = probe(src, "audio_podcast")
    t, plan = pending(client.store, media, [("audio", "", src, info)], "audio_podcast")
    commit(client.store, t, plan)
    assert client.verify()["valid"]
    result = client.verify(incremental=True, deep=True)
    assert result["probed"] == result["hashed"] == 1
    assert result["valid"] is not corrupt
    if corrupt:
        assert result["diagnostics"][0]["reason"] == "STREAM_INVALID"
    else:
        assert client.verify(incremental=True, deep=True)["reused"] == 1


def test_reparse_and_hard_links_rejected(client, sidecar, tmp_path):
    import _winapi

    original = sidecar.parent
    moved = tmp_path / "outside"
    original.rename(moved)
    _winapi.CreateJunction(str(moved), str(original))
    try:
        assert client.verify()["diagnostics"][0]["reason"] == "PATH_INVALID"
    finally:
        original.rmdir()
    moved.rename(original)
    extra = sidecar.with_name("alias.json")
    extra.hardlink_to(sidecar)
    assert client.verify()["diagnostics"][0]["reason"] == "PATH_INVALID"


def test_lease_changes_during_hash(store, media, monkeypatch):
    from kilidown.adapters import postprocess

    src = root_for() / ".kilidown-tmp" / "src.json"
    src.parent.mkdir(parents=True)
    src.write_text("{}")
    t, plan = pending(store, media, [("metadata_json", "", src, {})])
    real = postprocess.fingerprint

    def expire(p):
        value = real(p)
        store.recover()
        store.claim("owner-2")
        return value

    monkeypatch.setattr(postprocess, "fingerprint", expire)
    with pytest.raises(Failure, match="Expired worker lease"):
        commit(store, t, plan)
    with pytest.raises(Failure):
        store.finish(t, "completed", assets=[plan["entries"][0]["asset"]])
    assert src.exists() and not Path(plan["entries"][0]["asset"]["abs_path"]).exists()
    assert not store.rows("SELECT * FROM downloaded_assets")


@pytest.mark.parametrize("name", ["CON", "NUL.txt", "lpt1", "AUX.log", "COM¹.txt"])
def test_reserved_and_utf16(name, media):
    with pytest.raises(Failure):
        render(root_for(), name, media, "archive_4k")
    p = render(
        root_for(), "{uploader}/{title}", replace(media, uploader=name, title="🎥" * 300), "archive_4k"
    )
    assert p.parent.name == "_" + name and units(str(p)) <= 205 and media.bvid in p.name
    assert "\ufffd" not in str(p)


def test_waiting_job_after_clock_rewind(store, monkeypatch):
    store.submit({"inputs": ["AV1"]})
    task = store.claim("worker")
    store.finish(task, "retry_wait", Failure("RATE_LIMITED_412", retry_after_sec=30))
    monkeypatch.setattr("kilidown.adapters.storage.sqlite_store.time.time", lambda: 100.0)
    assert store.claim("early") is None
    assert store.one("SELECT next_retry FROM job_inputs")["next_retry"] == 1000
    monkeypatch.setattr("kilidown.adapters.storage.sqlite_store.time.time", lambda: 1001.0)
    assert store.claim("resumed")


def test_clock_rewind_bounded_shared_cooldown(store):
    store.hit("RATE_LIMITED_412", now=10000)
    with pytest.raises(Failure) as err:
        Store().admit("early", now=500)
    assert 0 < err.value.retry_after_sec <= 900
    deadline = store.risk()["cooldown_until"]
    with pytest.raises(Failure):
        store.admit("too-soon", now=deadline - 1)
    assert store.admit("probe", now=deadline)
    with pytest.raises(Failure):
        Store().admit("racing", now=deadline)
    store.probe_ok("probe")
    assert not Store().admit("ok", now=deadline + 1)


async def test_mcp_verify(client, sidecar):
    from mcp import Client as MCP

    from kilidown.entrypoints.mcp import build

    async with MCP(build(client)) as server:
        result = await server.call_tool("list_local_library", {"verify": True, "incremental": True})
        assert result.structured_content["checked"] == 1
        sidecar.unlink()
        result = await server.call_tool("list_local_library", {"deep": True, "archive_id": "archive-1"})
        assert result.structured_content["diagnostics"][0]["reason"] == "MISSING"


async def test_zero_progress_token_real_stdio(store):
    """Hold the scheduler lock so the RPC exercises waiting without outbound traffic."""
    with FileLock("worker.lock"):
        p = await asyncio.create_subprocess_exec(
            sys.executable,
            "-B",
            "-I",
            "-m",
            "kilidown",
            "mcp",
            "serve",
            env={**os.environ, **local_environment(), "KILIDOWN_HOME": str(home())},
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )

        async def send(method, params, rid=None):
            msg = {"jsonrpc": "2.0", "method": method, "params": params}
            if rid is not None:
                msg["id"] = rid
            p.stdin.write(json.dumps(msg).encode() + b"\n")
            await p.stdin.drain()

        async def read():
            return json.loads(await asyncio.wait_for(p.stdout.readline(), timeout=12))

        try:
            await send(
                "initialize",
                {
                    "protocolVersion": "2025-11-25",
                    "capabilities": {},
                    "clientInfo": {"name": "offline", "version": "1"},
                },
                1,
            )
            assert (await read())["id"] == 1
            await send("notifications/initialized", {})
            await send(
                "tools/call",
                {
                    "name": "download_media",
                    "arguments": {"input": "AV1", "wait_timeout_sec": 1},
                    "_meta": {"progressToken": 0},
                },
                2,
            )
            progress = await read()
            assert progress["method"] == "notifications/progress"
            assert progress["params"]["progressToken"] == 0
            reply = await read()
            assert reply["id"] == 2 and reply["result"]["structuredContent"]["wait_expired"]
            assert store.recent()[0]["status"] == "queued"
        finally:
            p.stdin.close()
            try:
                await asyncio.wait_for(p.wait(), timeout=5)
            except TimeoutError:
                p.kill()
                await p.wait()


@pytest.mark.parametrize("cached", [False, True])
def test_descriptor_rechecked_even_on_cache_hit(client, sidecar, monkeypatch, cached):
    from kilidown.core import integrity

    if cached:
        assert client.verify()["valid"]
    replacement = sidecar.with_name("other.json")
    replacement.write_bytes(sidecar.read_bytes())
    original = os.fstat
    calls = 0

    def changed(fd):
        nonlocal calls
        info = original(fd)
        if info.st_ino == sidecar.stat().st_ino:
            calls += 1
            if calls == 2:
                return replacement.stat()
        return info

    monkeypatch.setattr(integrity.os, "fstat", changed)
    result = client.verify(incremental=True)
    assert result["reused"] == 0
    assert result["diagnostics"][0]["reason"] == "CHANGED_DURING_SCAN"
    assert not client.store.rows("SELECT * FROM cache WHERE name LIKE 'verify:%'")
