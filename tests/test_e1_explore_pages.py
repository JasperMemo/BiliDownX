import subprocess
from pathlib import Path
from unittest.mock import Mock, call, patch

import pytest

from kilidown.adapters.bilibili import collections
from kilidown.core.explore_pages import UpPages, filter_items
from kilidown.domain import Failure

BV = "BV1xx411c7mD"
OTHER = "BV1xx411c7md"
UP = {"kind": "up", "mid": 42}


def page(*rows, more=False):
    return {"list": {"vlist": list(rows)}, "has_more": more}


def test_listed_reuses_one_page_and_expands_only_for_batch():
    client = Mock(spec_set=["signed"])
    client.signed.side_effect = [
        {**page({"bvid": BV, "videos": 2, "cid": 13}, more=True), "meta": {"name": "课程"}},
        page({"bvid": OTHER}),
    ]
    tick = Mock()
    with patch.object(collections, "read_page", wraps=collections.read_page) as read:
        rows = collections.listed(client, UP, tick)
        assert next(rows) == ({"bvid": BV, "videos": 2, "cid": None, "p": 1}, "课程")
        assert read.call_count == 1
        assert list(rows) == [
            ({"bvid": BV, "videos": 2, "cid": None, "p": 2}, "课程"),
            ({"bvid": OTHER}, ""),
        ]
        assert read.call_args_list == [call(client, UP, 1), call(client, UP, 2)]
    assert tick.call_args_list == [call("expanding"), call("expanding")]


def test_on_demand_and_local_filters(store, tmp_path):
    client = Mock(spec_set=["signed"])
    # 2024-01-01 00:00:00 UTC+8 and the preceding second.
    row = {"bvid": BV, "title": "课 Lesson", "created": 1704038400, "cid": 13, "videos": 3}
    client.signed.side_effect = [
        {"list": {"vlist": [row]}, "page": {"pn": 1, "ps": 30, "count": 31}},
        page({**row, "bvid": OTHER, "created": 1704038399}, {"bvid": "BV1000000000"}),
    ]
    pages = UpPages(client, "42")
    before = set(tmp_path.rglob("*"))
    first = pages.read(1)
    assert first["next_page"] == 2 and first["state"] == "ready"
    assert first["items"] == [
        {"bvid": BV, "title": "课 Lesson", "pubdate": 1704038400, "cid": 13, "origin": {**UP, "page": 1}}
    ]
    assert filter_items(first["items"], keyword="unmatched") == []
    assert client.mock_calls == [
        call.signed(
            "/x/space/wbi/arc/search", {"mid": 42, "pn": 1, "ps": 30, "order": "pubdate", "tid": 0}
        )
    ]
    second = pages.read(2)
    assert second["next_page"] is None and not second["limited"]
    items = first["items"] + second["items"]
    assert filter_items(items, keyword="LESSON", since="2024-01-01", until="2024-01-01") == items[:1]
    assert filter_items(items, until="2023-12-31") == items[1:2]
    assert items[1]["bvid"] == OTHER and items[2]["cid"] is None
    with pytest.raises(Failure, match="No more"):
        pages.read(3)
    assert client.signed.call_count == 2
    assert set(tmp_path.rglob("*")) == before
    assert not store.rows("SELECT * FROM jobs")


@pytest.mark.parametrize("since", ["2024-02-30", "2024-03-01", "20240201"])
def test_invalid_range(since):
    with pytest.raises(Failure):
        filter_items([], since=since, until="2024-02-29")


def test_repeated_content_and_cursor_do_not_advance():
    client = Mock(spec_set=["signed"])
    client.signed.side_effect = [
        page({"bvid": BV}, more=True),
        page({"bvid": OTHER}, more=True),
        page({"bvid": BV, "title": "changed"}),
        {**page({"bvid": "BV1000000000"}), "page": {"pn": 2}},
        page(),
    ]
    pages = UpPages(client, 42)
    pages.read(1)
    pages.read(2)
    with pytest.raises(Failure, match="Repeated page cursor"):
        pages.read(1)
    with pytest.raises(Failure, match="repeated a page"):
        pages.read(3)
    with pytest.raises(Failure, match="wrong cursor"):
        pages.read(3)
    assert pages.read(3)["state"] == "empty"
    assert client.signed.call_count == 5


def test_page_cap_and_invalid_requests():
    client = Mock(spec_set=["signed"])
    for mid in (None, 0, True, "42&pn=1"):
        with pytest.raises(Failure):
            UpPages(client, mid)
    pages = UpPages(client, 42)
    for number in (0, True, 2, 101):
        with pytest.raises(Failure):
            pages.read(number)
    client.signed.assert_not_called()
    for number in range(1, 101):
        client.signed.return_value = page({"bvid": f"BV1{number:09}"}, more=True)
        result = pages.read(number)
    assert result["limited"] and result["next_page"] is None
    with pytest.raises(Failure, match="100"):
        pages.read(101)
    assert client.signed.call_count == 100


@pytest.mark.parametrize(
    "error", [Failure("NETWORK_TIMEOUT"), Failure("RATE_LIMITED_412", retry_after_sec=60)]
)
def test_failure_retry_and_empty(error):
    client = Mock(spec_set=["signed"])
    client.signed.side_effect = [error, page(more=True), {}, page()]
    pages = UpPages(client, 42)
    with pytest.raises(Failure) as exc:
        pages.read(1)
    assert exc.value is error and client.signed.call_count == 1
    for _ in range(2):
        with pytest.raises(Failure) as exc:
            pages.read(1)
        assert exc.value.code == "VERIFY"
    result = pages.read(1)
    assert result["state"] == "empty" and result["next_page"] is None


def test_navigation():
    script = Path(__file__).resolve().parents[1] / "web/features/explore/explore.test.mjs"
    subprocess.run(["node", str(script)], check=True)
