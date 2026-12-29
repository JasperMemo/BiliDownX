import os
import sqlite3
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing

import pytest

from kilidown.adapters.storage.sqlite_store import Store, safe_sqlite
from kilidown.core.client import doctor
from kilidown.core.spawner import FileLock
from kilidown.core.template import home
from kilidown.domain import Failure, normalize


def test_sqlite_version(store, monkeypatch):
    assert safe_sqlite()
    for v in ((3, 44, 6), (3, 50, 7), (3, 51, 3), (3, 53, 1)):
        assert safe_sqlite(v)
    for v in ((3, 44, 5), (3, 50, 4), (3, 51, 0), (3, 51, 2)):
        assert not safe_sqlite(v)
    with closing(store.connect()) as c:
        assert c.autocommit
        for p, expected in [
            ("journal_mode", "wal"),
            ("foreign_keys", 1),
            ("busy_timeout", 500),
            ("synchronous", 2),
        ]:
            assert c.execute("PRAGMA " + p).fetchone()[0] == expected
    monkeypatch.setattr(sqlite3, "sqlite_version_info", (3, 50, 4))
    for op in (Store, doctor, store.connect):
        with pytest.raises(Failure, match="SQLITE_UNSAFE|patched|3.53"):
            op()


def test_inputs():
    assert normalize("bv1xx411c7mD") == "BV1xx411c7mD"
    assert (
        normalize("https://www.bilibili.com/video/BV1xx411c7mD/?p=2&token=secret") == "BV1xx411c7mD?p=2"
    )
    assert normalize("av123") == "AV123"
    assert normalize("https://b23.tv/Ab9?token=z") == "https://b23.tv/Ab9"
    for bad in (
        "https://127.0.0.1",
        "https://b23.tv@evil.com/a",
        "https://www.bilibili.com/video/BV1xx411c7mD?p=0",
        "BV1xx411c7mD?p=1&p=2",
        "AV123?P=1#\nX",
        "https://space.bilibili.com/1",
    ):
        with pytest.raises(Failure):
            normalize(bad)


def test_concurrent_offline_submit_replay(store, client):
    payload = {"inputs": ["BV1xx411c7mD", "https://b23.tv/Ab9"]}
    with ThreadPoolExecutor(8) as pool:
        results = list(pool.map(lambda _: Store().submit(payload, "same"), range(24)))
    assert len({r["job_id"] for r in results}) == 1
    assert len(store.rows("SELECT * FROM job_inputs")) == 2
    assert not store.rows("SELECT * FROM job_items")
    with pytest.raises(Failure):
        store.submit({"inputs": ["AV1"]}, "same")
    j = client.status(idempotency_key="same")
    assert (
        j["counts"] == {"queued": 2} and j["job_id"] == client.status(recent=True)["jobs"][0]["job_id"]
    )
    assert not client.status(j["job_id"])["resolution_complete"]
    assert store.one("PRAGMA integrity_check")["integrity_check"] == "ok"


def test_active_unique_epoch_and_control(store):
    jid = store.submit({"inputs": ["AV1", "AV2"]})["job_id"]
    a, b = store.claim("A"), store.claim("B")
    store.resolved(a, "same", "archive", {})
    with pytest.raises(Failure, match="Active work"):
        store.resolved(b, "same", "archive", {})
    store.recover()
    with pytest.raises(Failure):
        store.finish(a, "completed")
    c = store.claim("A")
    assert c["lease_epoch"] > a["lease_epoch"]
    with pytest.raises(Failure):
        store.tick(a)
    store.resolved(c, "same", "archive", {})
    store.control(jid, "pause")
    assert store.claim("another") is None
    store.finish(c, "completed")
    assert store.status(jid)["status"] == "paused"
    store.control(jid, "resume")
    d = store.claim("D")
    store.resolved(d, "same", "archive", {})
    store.control(jid, "cancel")
    with pytest.raises(Failure, match="CANCELLED"):
        store.tick(d)
    store.finish(d, "cancelled")
    assert store.status(jid)["status"] == "cancelled"
    assert store.control(jid, "retry_failed")["counts"] == {"completed": 1, "queued": 1}


def test_guarded_lock():
    with FileLock("worker.lock") as lock:
        if sys.platform == "win32":
            import win32api

            assert not win32api.GetHandleInformation(lock.handle) & 1
        else:
            assert not os.get_inheritable(lock.handle)
        assert not FileLock("worker.lock").acquire()
        p = subprocess.run(
            [
                sys.executable,
                "-I",
                "-c",
                "from kilidown.core.spawner import FileLock; print(FileLock('worker.lock').acquire())",
            ],
            capture_output=True,
            check=True,
        )
        assert p.stdout.strip() == b"False"
    (home() / "worker.lock").write_text(str(os.getpid()))
    with FileLock("worker.lock"):
        pass


def test_risk_half_open(store):
    assert not store.admit("safe", 100)
    assert store.hit("RATE_LIMITED_412", 100).retry_after_sec == 30
    with pytest.raises(Failure):
        Store().admit("second", 129)

    def try_probe(i):
        try:
            return Store().admit(str(i), 131)
        except Failure:
            return False

    with ThreadPoolExecutor(10) as pool:
        assert sum(pool.map(try_probe, range(10))) == 1
    assert store.admit("recovered", 177)
    store.probe_ok("stale")
    assert store.risk()["hits"] == 1
    store.probe_ok("recovered")
    assert store.risk()["hits"] == 0
    for delay in (30, 60, 300):
        assert store.hit("RISK_CONTROL_352", 200).retry_after_sec == delay


def test_lock_timeout(store):
    with store.tx():
        t = time.monotonic()
        with pytest.raises(Failure, match="STORAGE_BUSY"):
            store.submit({"inputs": ["AV1"]})
        assert time.monotonic() - t < 4
    assert not store.recent()


def test_actual_worker_recovers_offline_after_parent(tmp_path, store):
    from kilidown.core.worker import Worker

    jid = store.submit({"inputs": ["AV1"]}, generation="old")["job_id"]
    old = store.claim("stale")
    assert Worker().run(0)
    assert store.status(jid)["items"][0]["error"]["code"] == "ERR_AUTH_EXPIRED"
    with pytest.raises(Failure):
        store.tick(old)


def test_worker_releases_at_thirty_seconds(store, monkeypatch):
    from types import SimpleNamespace

    from kilidown.core import worker

    times = iter([0, 29.999, 30])
    sleeps = []

    def observe(delay):
        assert not FileLock("worker.lock").acquire()
        sleeps.append(delay)

    clock = SimpleNamespace(monotonic=lambda: next(times), sleep=observe)
    monkeypatch.setattr(worker, "time", clock)
    assert worker.Worker().run()
    assert sleeps == [0.35]
    with FileLock("worker.lock"):
        pass
