import json
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from kilidown.core.asset_state import Verification
from kilidown.core.basket import Basket, BasketItem, Policy, SourceRef
from kilidown.core.basket_preview import BasketPreview, preview_basket
from kilidown.core.template import home, root_for
from kilidown.domain import Failure, digest

BV = "BV1xx411c7mD"
OTHER = "BV1xx411c7mE"
SINGLE = SourceRef(kind="single")
FAVORITE = SourceRef(kind="favorite", list_id=1, title="收藏")
UP = SourceRef(kind="up", mid=2, title="作者")
SEASON = SourceRef(kind="season", list_id=3, title="合集")


def leaf(source=SINGLE, ref=BV, p=2, cid=None, **policy):
    return BasketItem(source=source, ref=ref, p=p, cid=cid, overrides=Policy(**policy))


@pytest.fixture
def calls(client, media, monkeypatch):
    calls = []

    def resolve(value):
        calls.append(value)
        ref, page = value.split("?p=")
        if page == "9":
            raise Failure("NOT_FOUND", "https://private.example/play")
        return replace(media, bvid=ref, cid=100 + int(page), p_index=int(page))

    monkeypatch.setattr(client, "remote", lambda: SimpleNamespace(resolve=resolve))
    return calls


def register(store, target, kind, fmt):
    aid = digest([target.archive_id, kind, "", fmt])
    path = str(Path(target.directory) / f"{kind}.{fmt}")
    with store.tx() as conn:
        conn.execute(
            "INSERT INTO downloaded_assets VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                aid,
                target.archive_id,
                kind,
                "",
                "default",
                path,
                10,
                "hash",
                fmt,
                BV,
                target.cid,
                "title",
                "up",
                "archive_1080p",
                "{}",
                0,
            ),
        )
    return aid


def test_common_case(client, calls, monkeypatch):
    def unexpected(*args, **kwargs):
        pytest.fail("unexpected probe or job")

    monkeypatch.setattr("kilidown.adapters.downloaders.probe", unexpected)
    monkeypatch.setattr("subprocess.Popen", unexpected)
    monkeypatch.setattr(client.store, "submit", unexpected)
    basket = Basket().add(leaf(), leaf(FAVORITE), leaf(UP, p=3), leaf(SEASON, OTHER, 1), revision=0)
    assert calls == []
    initial = preview_basket(client, basket)
    assert calls == [f"{BV}?p=2", f"{BV}?p=3", f"{OTHER}?p=1"]
    assert initial.counts == {"download": 3}
    assert not root_for().exists()
    p2, p3, _ = initial.targets
    assert p2.selections == basket.selections[:2]
    root_for().mkdir()
    ids = set()
    for row in (p2, p3):
        for kind, fmt in (
            ("video", "mp4"),
            ("subtitle", "srt"),
            ("metadata_json", "json"),
            ("nfo", "nfo"),
        ):
            ids.add(register(client.store, row, kind, fmt))
    ids.add(register(client.store, p2, "cover", "jpg"))
    # A language must be known for a verified subtitle to be reusable.
    with client.store.tx() as conn:
        conn.execute("UPDATE downloaded_assets SET lang='zh' WHERE kind='subtitle'")
    assert preview_basket(client, basket).counts == {"confirm": 2, "download": 1}
    evidence = Verification(
        {"checked": len(ids), "valid": True, "invalid_asset_ids": [], "diagnostics": []},
        frozenset(ids),
        123,
    )
    result = preview_basket(client, basket, verification=evidence)
    assert result.counts == {"skip": 1, "repair": 1, "download": 1}
    assert result.plan_digest != initial.plan_digest
    items = result.targets[1].asset_plan["items"]
    assert [item["kind"] for item in items if item["can_repair"]] == ["cover"]
    assert client.store.rows("SELECT * FROM jobs") == []
    assert not list(root_for().iterdir())
    assert "https:" not in result.model_dump_json()


def test_render_before_grouping(client, calls, tmp_path):
    with (home() / "config.toml").open("a") as cfg:
        cfg.write("other=" + json.dumps(str(tmp_path / "other")))
    basket = Basket(defaults=Policy(naming_template="{collection}/{bvid}")).add(
        leaf(FAVORITE),
        leaf(SEASON),
        leaf(SEASON, root_id="other"),
        leaf(SEASON, naming_template="{bvid}"),
        revision=0,
    )
    targets = preview_basket(client, basket).targets
    assert len({t.directory for t in targets}) == 4
    assert [Path(t.directory).parent.name for t in targets[:2]] == ["收藏", "合集"]
    assert targets[2].options["root"] == str(tmp_path / "other")
    assert len(calls) == 1


@pytest.mark.parametrize("override", [{"engine": "yt_dlp"}, {"assets": {"cover": "webp"}}])
def test_policy_conflict(client, calls, override):
    basket = Basket().add(leaf(), leaf(FAVORITE, **override), revision=0)
    with pytest.raises(Failure) as error:
        preview_basket(client, basket)
    assert error.value.code == "CONFLICT"
    assert client.store.rows("SELECT * FROM jobs") == []


def test_union_after_path_cleaning(client, calls):
    a = SourceRef(kind="favorite", list_id=1, title="a:b")
    b = SourceRef(kind="favorite", list_id=2, title="a?b")
    basket = Basket(defaults=Policy(naming_template="{collection}")).add(
        leaf(a, assets={"cover": False, "danmaku": "xml"}),
        leaf(b, assets={"danmaku": "ass"}),
        revision=0,
    )
    (target,) = preview_basket(client, basket).targets
    assert target.options["assets"]["danmaku"] == "both"
    assert target.options["assets"]["cover"] == "jpg"
    assert target.selections == basket.selections


def test_unresolved_and_drift_are_separate(client, calls):
    basket = Basket().add(leaf(), leaf(UP, p=9), leaf(FAVORITE, cid=999), revision=0)
    result = preview_basket(client, basket)
    assert result.counts == {"download": 1}
    assert [row.code for row in result.unresolved] == ["NOT_FOUND", "CONFLICT"]
    assert result.targets[0].selections == (leaf(),)
    assert "private" not in result.model_dump_json()


def test_snapshot_and_local_revalidation(client, calls, monkeypatch, tmp_path):
    basket = Basket().add(leaf(), revision=0)
    result = preview_basket(client, basket)
    token = result.plan_digest
    result.targets[0].options["assets"]["cover"] = "webp"
    result.targets[0].asset_plan["items"].clear()
    assert BasketPreview.model_validate_json(result.model_dump_json()).plan_digest == token
    result.check_current(client, basket, token)
    for changed in (
        basket.model_copy(update={"revision": 2}),
        basket.model_copy(update={"defaults": Policy(naming_template="{cid}")}),
        basket.model_copy(update={"selections": (leaf(SEASON),)}),
    ):
        with pytest.raises(Failure):
            result.check_current(client, changed, token)
    with pytest.raises(Failure):
        result.check_current(client, basket, "wrong")
    with monkeypatch.context() as patch:
        patch.setattr(client.vault, "session", lambda: {"generation": "new", "cookies": {"secret": "x"}})
        with pytest.raises(Failure):
            result.check_current(client, basket, token)
    (home() / "config.toml").write_text("[roots]\ndefault=" + json.dumps(str(tmp_path / "new")))
    with pytest.raises(Failure):
        result.check_current(client, basket, token)
    assert len(calls) == 1


def test_metadata_only_through_throttle(client, monkeypatch):
    events = []
    info = {
        "bvid": BV,
        "pages": [{"cid": 101}, {"cid": 102}],
        "title": "Title",
        "owner": {"name": "Owner"},
        "pubdate": 1700000000,
        "pic": "https://example.com/cover.jpg",
    }

    def get(url, **kwargs):
        events.append(url)
        assert kwargs["params"] == {"bvid": BV}
        return SimpleNamespace(status_code=200, content=b"{}", json=lambda: {"data": info})

    monkeypatch.setattr(client.store, "pace", lambda: events.append("pace"))
    monkeypatch.setattr(client.remote().http, "get", get)
    basket = Basket(defaults=Policy(naming_template="{quality}/{codec}")).add(
        leaf(), leaf(FAVORITE), revision=0
    )
    preview = preview_basket(client, basket)
    preview.check_current(client, basket, preview.plan_digest)
    assert events == ["pace", "https://api.bilibili.com/x/web-interface/view"]
    assert Path(preview.targets[0].directory).parent.name == "unknown"
    assert "example.com" not in preview.model_dump_json()
    assert client.store.rows("SELECT * FROM jobs") == []


def test_cooldown_stops_resolution(client, monkeypatch):
    refs = []

    def resolve(ref):
        refs.append(ref)
        raise Failure("RATE_LIMITED_412", retry_after_sec=30)

    monkeypatch.setattr(client, "remote", lambda: SimpleNamespace(resolve=resolve))
    with pytest.raises(Failure) as error:
        preview_basket(client, Basket().add(leaf(), leaf(UP, p=3), revision=0))
    assert error.value.retry_after_sec == 30
    assert refs == [f"{BV}?p=2"]
