import json
import os
import sqlite3
import subprocess
from pathlib import Path

import pytest

from kilidown.adapters.postprocess import commit, manifest, metadata
from kilidown.adapters.storage.relocate import confirm
from kilidown.core import relocate
from kilidown.core.integrity import verify_library
from kilidown.core.relocate import locate
from kilidown.core.template import home, root_for
from kilidown.domain import Failure


@pytest.fixture
def assets(store, media):
    root = root_for()
    stage = root / ".kilidown-tmp"
    stage.mkdir(parents=True)
    files = []
    for kind, name in (("metadata_json", "data.json"), ("nfo", "data.nfo")):
        source = stage / name
        source.write_bytes(name.encode())
        files.append((kind, "", source, {}))
    store.submit({"inputs": [media.bvid]})
    task = store.claim("worker")
    store.resolved(task, "key", "archive", metadata(media))
    plan = manifest(
        media, {"root_id": "default", "preset": "archive_1080p"}, "archive", root / "old", files, []
    )
    for phase in ("staged", "validated", "publishing"):
        store.publish(task, phase, plan)
    commit(store, task, plan)
    assert verify_library(store)["valid"]
    return [entry["asset"] for entry in plan["entries"]]


def move(asset, name):
    dest = root_for() / name
    dest.parent.mkdir(exist_ok=True, parents=True)
    return Path(asset["abs_path"]).rename(dest)


def snapshot(store):
    return [
        store.rows("SELECT * FROM " + table) for table in ("downloaded_assets", "publications", "cache")
    ]


def test_group_relocate(store, assets):
    choices = []
    for asset, name in zip(assets, ["new/新名称.json", "old/renamed.nfo"]):
        move(asset, name)
        plan = locate(store, asset["asset_id"], [name, name])
        assert plan.status == "matched"
        assert plan.public()["candidates"] == [name]
        choices.append((plan, name))
    with store.tx() as db:
        db.execute("INSERT INTO cache VALUES(?,?,0)", ("verify:" + assets[0]["asset_id"] + ":1", "old"))
        db.execute("INSERT INTO cache VALUES('unrelated','ok',0)")
    assert confirm(store, choices) == {
        "archive_id": "archive",
        "asset_ids": [a["asset_id"] for a in assets],
    }
    assert store.rows("SELECT name FROM cache") == [{"name": "unrelated"}]
    entries = json.loads(store.one("SELECT manifest FROM publications")["manifest"])["entries"]
    for (plan, name), old, entry in zip(choices, assets, entries):
        saved = store.one("SELECT * FROM downloaded_assets WHERE asset_id=?", (plan.asset_id,))
        assert saved == entry["asset"] == old | {"abs_path": str(root_for() / name)}
    assert verify_library(store, incremental=True)["hashed"] == 2
    with pytest.raises(Failure):
        confirm(store, choices)


def test_no_match_size_before_hash(store, assets, monkeypatch):
    asset = assets[0]
    moved = move(asset, "not_selected")
    (root_for() / "small").write_bytes(b"x")
    wrong = root_for() / "wrong"
    wrong.write_bytes(b"x" * asset["bytes"])
    calls = []
    original = relocate.fingerprint

    def record(path):
        calls.append(path)
        return original(path)

    monkeypatch.setattr(relocate, "fingerprint", record)
    before = snapshot(store)
    plan = locate(store, asset["asset_id"], ["small", "wrong", "missing"])
    assert calls == [wrong]
    assert plan.status == "no_match" and not plan.matches and moved.exists()
    assert snapshot(store) == before
    assert verify_library(store)["diagnostics"][0]["reason"] == "MISSING"


def test_multiple_and_copy(store, assets):
    asset = assets[0]
    source = Path(asset["abs_path"])
    for name in ("one", "two"):
        (root_for() / name).write_bytes(source.read_bytes())
    before = snapshot(store)
    copy = locate(store, asset["asset_id"], ["one"])
    assert copy.status == "copy"
    with pytest.raises(Failure):
        confirm(store, [(copy, "one")])
    source.unlink()
    plan = locate(store, asset["asset_id"], ["one", "two"])
    assert plan.status == "multiple" and plan.public()["candidates"] == ["one", "two"]
    for name in (None, "unlisted"):
        with pytest.raises(Failure):
            confirm(store, [(plan, name)])
    assert snapshot(store) == before
    confirm(store, [(plan, "two")])
    assert store.one("SELECT abs_path FROM downloaded_assets WHERE asset_id=?", (asset["asset_id"],))[
        "abs_path"
    ] == str(root_for() / "two")


@pytest.mark.parametrize(
    "name", ["../out", "C:/escape", "C:escape", "/rooted", "video:stream", "NUL", ".kilidown-tmp/file"]
)
def test_invalid_candidates(store, assets, name):
    with pytest.raises(Failure, match="PATH_INVALID"):
        locate(store, assets[0]["asset_id"], [name])


def test_junction(store, assets, tmp_path):
    other = tmp_path / "other"
    other.mkdir()
    link = root_for() / "junction"
    subprocess.run(["cmd", "/d", "/c", "mklink", "/J", str(link), str(other)], check=True)
    try:
        with pytest.raises(Failure, match="PATH_INVALID"):
            locate(store, assets[0]["asset_id"], ["junction/missing"])
    finally:
        link.rmdir()


@pytest.mark.parametrize(
    "change", ["active", "hash", "replace", "root", "returned", "occupied", "writer"]
)
def test_recheck(store, assets, change):
    asset = assets[0]
    target = move(asset, "target")
    plan = locate(store, asset["asset_id"], ["target"])
    if change == "active":
        with store.tx() as db:
            db.execute("UPDATE job_items SET active=1")
    elif change == "hash":
        target.write_bytes(b"x" * asset["bytes"])
    elif change == "replace":
        saved = target.rename(target.with_name("backup"))
        target.write_bytes(saved.read_bytes())
    elif change == "root":
        (home() / "config.toml").write_text(
            "[roots]\ndefault=" + json.dumps(str(target.parent / "other"))
        )
    elif change == "returned":
        Path(asset["abs_path"]).write_bytes(target.read_bytes())
    elif change == "occupied":
        with store.tx() as db:
            db.execute(
                "UPDATE downloaded_assets SET abs_path=? WHERE asset_id=?",
                (str(target), assets[1]["asset_id"]),
            )
    before = snapshot(store)
    with target.open("r+b" if change == "writer" else "rb"), pytest.raises(Failure):
        confirm(store, [(plan, "target")])
    assert snapshot(store) == before


def test_rollback_after_index_and_cache_changes(store, assets):
    choices = []
    for asset in assets:
        name = asset["kind"]
        move(asset, name)
        choices.append((locate(store, asset["asset_id"], [name]), name))
    with store.tx() as db:
        db.execute("""CREATE TRIGGER abort_manifest AFTER UPDATE ON publications
                      BEGIN SELECT RAISE(ABORT, 'injected'); END""")
    before = snapshot(store)
    with pytest.raises(sqlite3.IntegrityError, match="injected"):
        confirm(store, choices)
    assert snapshot(store) == before


def test_non_system_writes(store, assets, monkeypatch):
    for path in (
        store.path,
        root_for(),
        home(),
        *(
            Path(os.environ[key])
            for key in ("TEMP", "TMP", "TMPDIR", "APPDATA", "LOCALAPPDATA", "XDG_CACHE_HOME")
        ),
    ):
        assert path.resolve().drive.upper() not in {"", "C:"}
    connect = sqlite3.connect
    open_path = Path.open

    def checked_connect(path, **kwargs):
        assert Path(path).resolve() == store.path.resolve()
        return connect(path, **kwargs)

    def read_only(path, mode="r", *args, **kwargs):
        assert mode in {"r", "rb"}
        return open_path(path, mode, *args, **kwargs)

    move(assets[0], "target")
    monkeypatch.setattr(sqlite3, "connect", checked_connect)
    monkeypatch.setattr(Path, "open", read_only)
    plan = locate(store, assets[0]["asset_id"], ["target"])
    confirm(store, [(plan, "target")])


def test_component():
    script = Path(__file__).resolve().parents[1] / "web/features/relocate/relocate.test.mjs"
    subprocess.run(["node", str(script)], check=True, timeout=15)
