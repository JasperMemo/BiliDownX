import json
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from threading import Barrier
from types import SimpleNamespace

import pytest

from kilidown.adapters.storage import basket as storage
from kilidown.adapters.storage.basket import BasketStore
from kilidown.core.basket import Basket, BasketItem, Policy, SourceRef
from kilidown.core.basket_preview import preview_basket
from kilidown.core.basket_submit import submit_basket
from kilidown.core.presets import save_preset
from kilidown.core.template import home
from kilidown.domain import Failure
from kilidown.schemas import Overrides

KEY = "basket:one"


@pytest.fixture
def preview(client, media, monkeypatch):
    def resolve(ref):
        page = int(ref.split("?p=")[1])
        return replace(media, p_index=page, cid=100 + page)

    monkeypatch.setattr(client, "remote", lambda: SimpleNamespace(resolve=resolve))
    item = BasketItem(source=SourceRef(kind="favorite", list_id=1, title="收藏"), ref=media.bvid, p=3)
    other = BasketItem(
        source=SourceRef(kind="up", mid=2, title="作者"),
        ref=media.bvid,
        p=2,
        overrides=Policy(preset="audio_podcast"),
    )
    draft = Basket().add(item, other, revision=0)
    BasketStore().save(draft, expected_revision=0)
    return preview_basket(client, draft)


def submit(client, preview, key=KEY):
    return submit_basket(client, preview, plan_digest=preview.plan_digest, idempotency_key=key)


def frozen():
    (path,) = BasketStore().root.glob("basket.submit.*.json")
    assert path.resolve().is_relative_to(home()) and path.drive.upper() != "C:"
    return json.loads(path.read_bytes())


def test_ordered_leaf_job_and_receipt(client, preview, monkeypatch):
    monkeypatch.setattr(client, "remote", lambda: pytest.fail("unexpected resolution"))
    receipt = submit(client, preview)
    assert receipt["accepted_inputs"] == 2
    assert frozen()["receipt"] == receipt
    assert frozen()["preview"] == preview.model_dump(mode="json")
    assert "https:" not in json.dumps(frozen())
    job = client.store.one("SELECT * FROM jobs")
    assert job["job_id"] == receipt["job_id"]
    assert job["generation"] == preview.account_generation
    spec = json.loads(job["spec"])
    assert [row["options"] for row in spec["batch"]] == [t.options for t in preview.targets]
    rows = client.store.rows("SELECT source FROM job_inputs ORDER BY pos")
    assert [row["source"] for row in rows] == spec["inputs"]
    assert [json.loads(row["source"]) for row in rows] == [
        {"index": 0, "ref": "BV1xx411c7mD?p=3", "cid": 103, "collection": "收藏"},
        {"index": 1, "ref": "BV1xx411c7mD?p=2", "cid": 102, "collection": "作者"},
    ]
    monkeypatch.setattr(client.store, "submit", lambda *args: pytest.fail("already receipted"))
    assert submit(client, preview) == receipt


def test_double_click(client, preview):
    barrier = Barrier(2)

    def click():
        barrier.wait(timeout=5)
        return submit(client, preview)

    with ThreadPoolExecutor(2) as pool:
        futures = [pool.submit(click) for _ in range(2)]
        first, second = [future.result() for future in futures]
    assert first == second == frozen()["receipt"]
    assert len(client.store.recent()) == 1


def test_revisions_and_digest(client, preview):
    with pytest.raises(Failure, match="摘要"):
        submit_basket(client, preview, plan_digest="wrong", idempotency_key=KEY)
    assert not client.store.recent()
    submit(client, preview)
    store = BasketStore()
    draft = store.load()
    updated = draft.add(draft.selections[0].model_copy(update={"p": 4}), revision=1)
    store.save(updated, expected_revision=1)
    current = preview_basket(client, updated)
    for stale in (preview, current):
        with pytest.raises(Failure) as exc:
            submit(client, stale)
        assert exc.value.code == "CONFLICT"
    assert submit(client, current, "new")["accepted_inputs"] == 3
    assert len(client.store.recent()) == 2


@pytest.mark.parametrize("drift", ["generation", "root"])
def test_stale_preview(client, preview, monkeypatch, tmp_path, drift):
    if drift == "generation":
        monkeypatch.setattr(client.vault, "session", lambda: {"generation": "new"})
    else:
        (home() / "config.toml").write_text("[roots]\ndefault=" + json.dumps(str(tmp_path / "new")))
    with pytest.raises(Failure) as exc:
        submit(client, preview)
    assert exc.value.code == "CONFLICT"
    assert not client.store.recent()


def test_preset_template_changed(client, preview):
    save_preset("local", "archive_1080p", Overrides(naming_template="{bvid}"))
    store = BasketStore()
    item = store.load().selections[0].model_copy(update={"p": 4, "overrides": Policy(preset="local")})
    draft = store.save(store.load().add(item, revision=1), expected_revision=1)
    plan = preview_basket(client, draft)
    save_preset("local", None, Overrides(naming_template="{bvid}/{cid}"))
    with pytest.raises(Failure) as exc:
        submit(client, plan)
    assert exc.value.code == "CONFLICT"
    assert not client.store.recent()


def test_failed_receipt_replace_and_snapshot_integrity(client, preview, monkeypatch):
    replace_file = storage.os.replace

    def interrupt(source, destination):
        if destination.exists() and destination.name.startswith("basket.submit."):
            raise OSError("receipt interrupted")
        replace_file(source, destination)

    with monkeypatch.context() as patch:
        patch.setattr(storage.os, "replace", interrupt)
        with pytest.raises(OSError, match="receipt interrupted"):
            submit(client, preview)
    record = frozen()
    assert record["receipt"] is None and record["plan_digest"] == preview.plan_digest
    assert not list(BasketStore().root.glob("*.tmp"))
    receipt = submit_basket(client, plan_digest=preview.plan_digest, idempotency_key=KEY)
    assert receipt["job_id"] == client.store.recent()[0]["job_id"]
    record["preview"]["targets"][0]["cid"] += 1
    path = next(BasketStore().root.glob("basket.submit.*.json"))
    path.write_text(json.dumps(record))
    with pytest.raises(Failure) as exc:
        submit(client, preview)
    assert exc.value.code == "CONFLICT"
    assert len(client.store.recent()) == 1


@pytest.mark.parametrize("committed", [False, True])
def test_restart_without_receipt(client, preview, monkeypatch, committed):
    original = client.store.submit

    def crash(*args):
        assert frozen()["idempotency_key"] == KEY
        assert frozen()["receipt"] is None
        if committed:
            original(*args)
        raise OSError("crash")

    with monkeypatch.context() as patch:
        patch.setattr(client.store, "submit", crash)
        with pytest.raises(OSError, match="crash"):
            submit(client, preview)
    before = client.store.recent()
    assert len(before) == int(committed)
    monkeypatch.setattr(client, "remote", lambda: pytest.fail("unexpected resolution"))
    with pytest.raises(Failure):
        submit_basket(client, idempotency_key=KEY, plan_digest="wrong")
    receipt = submit_basket(client, idempotency_key=KEY, plan_digest=preview.plan_digest)
    assert frozen()["receipt"] == receipt
    assert len(client.store.recent()) == 1
    if committed:
        assert before[0]["job_id"] == receipt["job_id"]


@pytest.mark.parametrize(
    "field,value", [("token", "secret"), ("Cookie", "secret"), ("url", "https://cdn.example/play")]
)
def test_sensitive_options(client, preview, field, value):
    target = preview.targets[0]
    unsafe = target.model_copy(update={"options_json": json.dumps(target.options | {field: value})})
    with pytest.raises(Failure):
        submit(client, preview.model_copy(update={"targets": (unsafe,)}))
    assert not list(BasketStore().root.glob("basket.submit.*"))
    assert not client.store.recent()


def test_reject_system_drive_before_write(client, preview, monkeypatch):
    monkeypatch.setenv("KILIDOWN_HOME", r"C:\forbidden")
    monkeypatch.setattr(storage, "private_dir", lambda: pytest.fail("must reject before mkdir"))
    with pytest.raises(ValueError, match="非 C"):
        submit(client, preview)
