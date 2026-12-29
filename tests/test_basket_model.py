import json

import pytest
from pydantic import ValidationError

from kilidown.core.basket import Basket, BasketItem, Policy, RevisionConflict, SourceRef

BV = "BV1AbC123456"
SINGLE = SourceRef(kind="single")
FAVORITE = SourceRef(kind="favorite", list_id=7, title="收藏")
UP = SourceRef(kind="up", mid=42)
SEASON = SourceRef(kind="season", mid=42, list_id=7, chapter="第一章", title="合集")


def leaf(source=SINGLE, *, ref=BV, p=2, cid=22, **overrides):
    return BasketItem(source=source, ref=ref, p=p, cid=cid, title="示例", overrides=Policy(**overrides))


def test_four_selections_three_targets_and_order():
    selections = leaf(), leaf(FAVORITE), leaf(UP, p=3, cid=33), leaf(SEASON, ref="BV1Xyz123456", cid=44)
    basket = Basket().add(*selections, revision=0)
    assert basket.selections == selections
    assert [row.sources for row in basket.items] == [(SINGLE, FAVORITE), (UP,), (SEASON,)]
    assert basket.items[0].selections == selections[:2]
    assert basket.add(*selections, revision=1) is basket


def test_unresolved_sources_parts_and_case_are_distinct():
    entries = (
        leaf(cid=None),
        leaf(FAVORITE, cid=None),
        leaf(FAVORITE, cid=None, p=3),
        leaf(),
        leaf(ref="BV1abc123456"),
        leaf(cid=23),
        leaf(p=3),
    )
    basket = Basket().add(*entries, entries[0], revision=0)
    assert len(basket.items) == len(entries)
    assert basket.selections == entries
    assert basket.selections[0].ref == BV


def test_variants_defaults_and_regrouping_preserve_overrides():
    selections = (
        leaf(),
        leaf(UP, root_id="other"),
        leaf(FAVORITE),
        leaf(SEASON, naming_template="{bvid}"),
    )
    basket = Basket().add(*selections, revision=0)
    assert len(basket.items) == 3
    defaults = Policy(root_id="main", naming_template="{collection}/{title}")
    split = basket.apply_defaults(defaults, revision=1)
    assert [row.selections[0] for row in split.items] == list(selections)
    assert split.items[1].policy.root_id == "other"
    assert split.items[3].policy == Policy(root_id="main", naming_template="{bvid}")
    assert split.apply_defaults(defaults, revision=2) is split
    assert split.undo(revision=2).items == basket.items
    merged = split.apply_defaults(Policy(root_id="other", naming_template="{bvid}"), revision=2)
    assert len(merged.items) == 1
    assert merged.items[0].selections == selections


def test_remove_detaches_only_matching_source_and_undo_advances_revision():
    basket = Basket().add(leaf(), leaf(FAVORITE), leaf(FAVORITE, p=3, cid=33), revision=0)
    partial = basket.remove_source(FAVORITE, item=leaf(FAVORITE), revision=1)
    assert [row.sources for row in partial.items] == [(SINGLE,), (FAVORITE,)]
    removed = partial.remove_source(SINGLE, revision=2)
    assert removed.selections == (leaf(FAVORITE, p=3, cid=33),)
    assert removed.remove_source(SINGLE, revision=3) is removed
    restored = removed.undo(revision=3)
    assert restored.revision == 4
    assert restored.selections == partial.selections
    assert restored.undo(revision=4) is restored
    assert basket.undo(revision=1).selections == ()


def test_stale_revision_rejected_even_for_noops():
    basket = Basket().add(leaf(), revision=0)
    for edit, args in (
        (basket.add, (leaf(),)),
        (basket.remove_source, (UP,)),
        (basket.apply_defaults, (Policy(),)),
        (basket.undo, ()),
    ):
        with pytest.raises(RevisionConflict):
            edit(*args, revision=0)
    assert basket.revision == 1


def test_limit_inputs_before_cross_source_merge():
    entries = [leaf(SourceRef(kind="up", mid=i)) for i in range(1, 502)]
    basket = Basket().add(*entries[:-1], revision=0)
    assert len(basket.items) == 1
    with pytest.raises(ValueError, match="500.*分篮"):
        basket.add(entries[-1], revision=1)
    assert len(basket.selections) == 500


def test_expansion_limit_and_deserialization():
    entries = [leaf(FAVORITE, p=i, cid=i) for i in range(1, 1002)]
    basket = Basket().add(*entries[:-1], revision=0)
    assert len(basket.items) == 1000
    with pytest.raises(ValueError, match="1000.*分篮"):
        basket.add(entries[-1], revision=1)
    with pytest.raises(ValueError, match="1000.*分篮"):
        Basket.model_validate({"selections": entries})


def test_json_round_trip_including_history_and_policy():
    entry = leaf(SEASON, assets={"cover": "webp"}, format={"audio_codec": "aac"})
    basket = Basket().add(entry, leaf(FAVORITE, cid=None), revision=0)
    changed = basket.apply_defaults(Policy(preset="archive_4k"), revision=1)
    payload = json.loads(json.dumps(changed.model_dump(mode="json")))
    restored = Basket.model_validate(payload)
    assert restored == changed
    assert restored.undo(revision=2).selections == basket.selections
    assert restored.items[0].policy.assets.cover == "webp"
    assert restored.selections[0].source.chapter == "第一章"


@pytest.mark.parametrize("field", ["cookie", "play_url", "headers", "url"])
def test_reject_unknown_sensitive_fields_at_each_level(field):
    basket = Basket().add(leaf(), revision=0)
    payload = basket.model_dump(mode="json")
    item = payload["selections"][0]
    for obj in (
        payload,
        payload["previous"],
        payload["defaults"],
        item,
        item["source"],
        item["overrides"],
    ):
        obj[field] = "synthetic"
        with pytest.raises(ValidationError):
            Basket.model_validate(payload)
        del obj[field]


@pytest.mark.parametrize("value", ["https://invalid.example/test.m4s", "SESSDATA=synthetic"])
def test_reject_sensitive_values_in_allowed_fields(value):
    with pytest.raises(ValidationError):
        leaf(ref=value)
    with pytest.raises(ValidationError):
        SourceRef(kind="single", title=value)
    with pytest.raises(ValidationError):
        leaf(naming_template=value)


def test_typed_list_ids():
    with pytest.raises(ValidationError):
        SourceRef(kind="favorite")
    with pytest.raises(ValidationError):
        SourceRef(kind="up", list_id=7)
    with pytest.raises(ValidationError):
        SourceRef(kind="series", list_id=True)
    assert len(Basket().add(leaf(FAVORITE, cid=None), leaf(SEASON, cid=None), revision=0).items) == 2
