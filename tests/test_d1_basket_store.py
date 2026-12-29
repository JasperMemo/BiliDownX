import json
import os
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier

import pytest

from kilidown.adapters.storage import basket as storage
from kilidown.adapters.storage.basket import BasketStore
from kilidown.core.basket import Basket, BasketItem, Policy, RevisionConflict, SourceRef
from kilidown.core.template import home

ITEM = BasketItem(source=SourceRef(kind="single"), ref="BV1xx411c7mD", overrides=Policy(root_id="other"))
FIRST = Basket().add(ITEM, revision=0)
SECOND = FIRST.apply_defaults(Policy(root_id="new"), revision=1)


def test_empty_round_trip_and_private_paths(monkeypatch):
    store = BasketStore()
    assert store.load() == Basket()
    assert not store.path.exists()
    replacements = []
    replace = os.replace

    def track(src, dst):
        assert src.parent == dst.parent == home() / "private"
        assert src.drive.upper() != "C:" and src.suffix == ".tmp"
        replacements.append(dst)
        replace(src, dst)

    monkeypatch.setattr(os, "replace", track)
    store.save(FIRST, expected_revision=0)
    store.save(SECOND, expected_revision=1)
    assert replacements == [store.backup, store.path] * 2
    assert BasketStore().load() == SECOND
    assert BasketStore().load().undo(revision=2).selections == FIRST.selections
    assert set(store.root.iterdir()) == {store.path, store.backup, store.root / "basket.lock"}


def test_refuse_c_before_creation(monkeypatch):
    monkeypatch.setenv("KILIDOWN_HOME", r"C:\blocked-basket")
    monkeypatch.setattr(storage, "private_dir", lambda: pytest.fail("unexpected directory creation"))
    with pytest.raises(ValueError, match="非 C"):
        BasketStore()


def test_two_windows():
    windows = [BasketStore(), BasketStore()]
    barrier = Barrier(2)

    def save(window, root):
        draft = window.load()
        updated = draft.apply_defaults(Policy(root_id=root), revision=draft.revision)
        barrier.wait(timeout=5)
        try:
            return window.save(updated, expected_revision=draft.revision)
        except RevisionConflict:
            return None

    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(save, windows, ["one", "two"]))
    assert results.count(None) == 1
    assert windows[0].load() in results
    with pytest.raises(RevisionConflict):
        windows[1].save(FIRST, expected_revision=0)
    with pytest.raises(RevisionConflict):
        windows[1].save(FIRST, expected_revision=1)
    assert windows[0].load() in results


def test_recovery_and_interrupted_replace(monkeypatch):
    store = BasketStore()
    store.save(FIRST, expected_revision=0)
    replace = os.replace

    def interrupt(src, dst):
        if dst == store.path:
            raise OSError("interrupted")
        replace(src, dst)

    with monkeypatch.context() as patch:
        patch.setattr(os, "replace", interrupt)
        with pytest.raises(OSError, match="interrupted"):
            store.save(SECOND, expected_revision=1)
    assert store.load() == FIRST
    assert not list(store.root.glob("*.tmp"))
    store.save(SECOND, expected_revision=1)
    store.path.write_bytes(b'{"schema_version":1,"basket":')
    assert BasketStore().load() == FIRST
    assert store.path.read_bytes() == store.backup.read_bytes()
    store.path.unlink()
    assert store.load() == FIRST
    store.save(SECOND, expected_revision=1)
    assert store.load() == SECOND


def test_size_limit(monkeypatch):
    store = BasketStore()
    store.save(FIRST, expected_revision=0)
    monkeypatch.setattr(storage, "MAX_DRAFT_BYTES", store.path.stat().st_size)
    with pytest.raises(ValueError, match="过大"):
        store.save(SECOND, expected_revision=1)
    assert store.load() == FIRST
    with store.path.open("ab") as stream:
        stream.write(b" ")
    with pytest.raises(ValueError, match="过大"):
        store.load()


@pytest.mark.parametrize("key,value", [("token", "secret"), ("cookie", "sid=x"), ("revision", "1")])
def test_invalid_document(key, value):
    store = BasketStore()
    store.save(FIRST, expected_revision=0)
    doc = json.loads(store.path.read_bytes())
    doc["basket"][key] = value
    store.path.write_text(json.dumps(doc))
    with pytest.raises(ValueError):
        store.load()
    doc["basket"] = FIRST.model_dump(mode="json")
    doc["schema_version"] = 2
    store.path.write_text(json.dumps(doc))
    with pytest.raises(ValueError, match="版本"):
        store.save(SECOND, expected_revision=1)


@pytest.mark.parametrize(
    "title", ["access_token=secret", "Cookie: sid=x", "https://cdn/x", "Bearer abc"]
)
def test_sensitive_write_rejected(title):
    store = BasketStore()
    entry = ITEM.model_copy(update={"title": title})
    draft = Basket().add(entry, revision=0)
    with pytest.raises(ValueError):
        store.save(draft, expected_revision=0)
    assert not store.path.exists() and not store.backup.exists()


def test_drawer():
    script = Path(__file__).resolve().parents[1] / "web/features/basket/basket.test.mjs"
    subprocess.run(["node", script], check=True, timeout=20)
