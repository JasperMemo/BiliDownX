"""Standalone storage and publication checks for native Windows and macOS."""

import json
import os
import sqlite3
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from threading import Barrier

import pytest

from kilidown.adapters import postprocess
from kilidown.adapters.storage.sqlite_store import Store, safe_sqlite
from kilidown.core.integrity import verify_library
from kilidown.domain import Failure, Media
from kilidown.ports import volumes


def test_import_without_windows_adapters():
    subprocess.run(
        [
            sys.executable,
            "-B",
            "-c",
            """
import sys
def guard(event, args):
    if event == "import" and args[0].startswith(("win32", "pywintypes")):
        raise AssertionError(args[0])
sys.addaudithook(guard)
from kilidown.adapters.storage import sqlite_store
from kilidown.adapters import postprocess
from kilidown.core import integrity
""",
        ],
        check=True,
        timeout=15,
    )


@pytest.mark.parametrize("branch,patch", [((3, 44), 6), ((3, 50), 7), ((3, 51), 3)])
def test_wal_thresholds(branch, patch):
    assert not safe_sqlite((*branch, patch - 1))
    assert safe_sqlite((*branch, patch))


def test_runtime_gate_on_open_and_reconnect(tmp_path, monkeypatch):
    store = Store(tmp_path / "state.db")
    with closing(store.connect()) as db:
        assert db.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
        assert db.execute("PRAGMA synchronous").fetchone()[0] == 2
    monkeypatch.setattr(sqlite3, "sqlite_version_info", (3, 51, 2))
    with pytest.raises(Failure, match="SQLITE_UNSAFE"):
        store.connect()
    with pytest.raises(Failure) as exc:
        Store(tmp_path / "unsafe.db")
    assert exc.value.code == "SQLITE_UNSAFE"
    assert not (tmp_path / "unsafe.db").exists()


@pytest.mark.parametrize("volume", [(b"apfs", False), (b"hfs", True)])
def test_mac_store_rejects_nonlocal_or_non_apfs(tmp_path, monkeypatch, volume):
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(volumes, "_mac_volume", lambda path: volume)
    with pytest.raises(Failure, match="Local APFS"):
        Store(tmp_path / "invalid.db")


def test_unsupported_platform(tmp_path, monkeypatch):
    src = tmp_path / "src"
    src.write_bytes(b"private")
    monkeypatch.setattr(sys, "platform", "linux")
    with pytest.raises(Failure, match="Unsupported platform"):
        Store(tmp_path / "invalid.db")
    with pytest.raises(Failure, match="Unsupported platform"):
        postprocess._publish_exclusive(src, tmp_path / "dst")
    assert src.read_bytes() == b"private"


def test_native_exclusive_race(tmp_path):
    sources = [tmp_path / "a", tmp_path / "b"]
    dst = tmp_path / "winner"
    start = Barrier(2, timeout=10)

    def publish(src):
        src.write_text(src.name)
        start.wait()
        try:
            postprocess._publish_exclusive(src, dst)
            return True
        except FileExistsError:
            return False

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(publish, sources))
    assert sorted(outcomes) == [False, True]
    winner = sources[outcomes.index(True)]
    loser = sources[outcomes.index(False)]
    assert not winner.exists() and dst.read_text() == winner.name
    assert loser.read_text() == loser.name


@pytest.fixture
def publishing(tmp_path, monkeypatch):
    state = tmp_path / "state"
    state.mkdir()
    root = tmp_path / "archive"
    monkeypatch.setenv("KILIDOWN_HOME", str(state))
    (state / "config.toml").write_text("[roots]\ndefault=" + json.dumps(str(root)), encoding="utf8")
    store = Store()
    media = Media("BV1xx411c7mD", 1, 1, "Title", "UP", "2026-12-12", 1, "")
    store.submit({"inputs": [media.bvid]})
    task = store.claim("first")
    store.resolved(task, "work", "archive", {})
    src = root / ".kilidown-tmp" / "source.json"
    src.parent.mkdir(parents=True)
    src.write_bytes(b"123")
    plan = postprocess.manifest(
        media,
        {"root_id": "default", "preset": "archive_1080p"},
        "archive",
        root / "target",
        [("metadata_json", "", src, {})],
        [],
    )
    for phase in ("staged", "validated", "publishing"):
        store.publish(task, phase, plan)
    return store, task, plan, Path(plan["entries"][0]["asset"]["abs_path"])


def test_late_writer_and_failed_stage(publishing, monkeypatch):
    store, task, plan, dst = publishing
    publish = postprocess._publish_exclusive

    def take_destination(src, target):
        target.write_bytes(b"other")
        publish(src, target)

    monkeypatch.setattr(postprocess, "_publish_exclusive", take_destination)
    with pytest.raises(Failure) as exc:
        postprocess.commit(store, task, plan)
    assert exc.value.code == "ALREADY_EXISTS"
    assert dst.read_bytes() == b"other"
    assert Path(plan["entries"][0]["source"]).read_bytes() == b"123"
    store.finish(task, "failed", exc.value)
    assert store.status(task["job_id"])["items"][0]["error"]["failed_stage"] == "publishing"


@pytest.mark.parametrize("tamper", [False, True])
def test_replay_after_publication(publishing, tamper):
    store, task, plan, dst = publishing

    def interrupt(count):
        raise InterruptedError

    with pytest.raises(InterruptedError):
        postprocess.commit(store, task, plan, inject=interrupt)
    assert dst.read_bytes() == b"123" and not store.rows("SELECT * FROM downloaded_assets")
    store = Store()
    store.recover()
    resumed = store.claim("second")
    assert resumed["phase"] == "publishing"
    persisted = json.loads(resumed["manifest"])
    if tamper:
        dst.write_bytes(b"456")
        with pytest.raises(Failure, match="Cannot reconcile"):
            postprocess.commit(store, resumed, persisted)
        assert not store.rows("SELECT * FROM downloaded_assets")
        assert dst.read_bytes() == b"456"
        return
    postprocess.commit(store, resumed, persisted)
    assert len(store.rows("SELECT * FROM downloaded_assets")) == 1
    assert verify_library(store, incremental=True)["hashed"] == 1
    assert verify_library(store, incremental=True)["reused"] == 1
    old = dst.stat()
    dst.write_bytes(b"456")
    os.utime(dst, ns=(old.st_atime_ns, old.st_mtime_ns))
    report = verify_library(store, incremental=True)
    assert report["hashed"] == 1 and report["diagnostics"][0]["reason"] == "HASH_MISMATCH"
