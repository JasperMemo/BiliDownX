from unittest.mock import Mock, call

import pytest

from kilidown.adapters.bilibili import API, Bili
from kilidown.core.explore import explore_single
from kilidown.domain import Failure

BVID = "BV1xx411c7mD"
OTHER = "BV1xx411c7md"


def test_p3_and_season_share_one_view_request(store):
    info = {
        "bvid": BVID,
        "title": "课程",
        "owner": {"mid": "42"},
        "pages": [{"part": "练习", "cid": cid} for cid in (11, 12, 13)],
        "ugc_season": {
            "id": 7,
            "title": "合集",
            "sections": [
                {
                    "id": 8,
                    "title": "第一章",
                    "episodes": [
                        {"bvid": BVID, "title": "练习", "page": {"page": 3, "cid": 13}},
                        {"arc": {"bvid": OTHER, "title": "练习"}, "cid": 21},
                        {"title": "无引用"},
                    ],
                },
                {"id": 9, "title": "第二章", "episodes": []},
            ],
        },
    }
    bili = Mock(spec_set=Bili)
    bili.json.return_value = info
    bili.video_info.side_effect = lambda value: Bili.video_info(bili, value)
    value = f"https://www.bilibili.com/video/{BVID}/?p=3"
    result = explore_single(bili, value)

    assert bili.video_info.call_count == 1
    assert bili.mock_calls == [
        call.video_info(value),
        call.json(API + "/x/web-interface/view", {"bvid": BVID}),
    ]
    assert result["state"] == "ready"
    assert result["pages"] == [
        {"bvid": BVID, "page": n, "cid": 10 + n, "title": "练习"} for n in (1, 2, 3)
    ]
    assert result["current"] == result["pages"][2]
    assert result["up"] == {"kind": "up", "mid": 42}
    season = result["ugc_season"]
    assert season["id"] == 7 and season["title"] == "合集"
    first, second = season["sections"]
    assert first["id"] == 8 and first["title"] == "第一章"
    assert first["episodes"] == [
        result["current"],
        {"bvid": OTHER, "page": None, "cid": 21, "title": "练习"},
    ]
    assert second == {"id": 9, "title": "第二章", "episodes": []}
    assert not store.rows("SELECT * FROM jobs")


def test_multiple_parts_wait_for_selection():
    client = Mock(spec_set=["video_info"])
    client.video_info.return_value = ({"bvid": BVID, "pages": [{"cid": 1}, {"cid": 2}]}, "")
    result = explore_single(client, BVID)
    assert result["state"] == "choose_part"
    assert result["current"] is None
    client.video_info.assert_called_once_with(BVID)


@pytest.mark.parametrize("owner", [None, {}, {"mid": 0}, {"mid": "unknown"}])
def test_single_part_without_related_entries(owner):
    client = Mock(spec_set=["video_info"])
    info = {"bvid": BVID, "owner": owner, "pages": [{"cid": 1}], "season_id": 123}
    client.video_info.return_value = (info, "")
    result = explore_single(client, BVID)
    assert result["state"] == "ready"
    assert result["current"]["page"] == 1
    assert result["up"] is None and result["ugc_season"] is None
    client.video_info.assert_called_once_with(BVID)


def test_empty_results_preserve_confirmed_season():
    client = Mock(spec_set=["video_info"])
    info = {"bvid": BVID, "pages": [], "ugc_season": {"id": 3, "sections": []}}
    client.video_info.return_value = (info, "")
    result = explore_single(client, BVID)
    assert result["state"] == "empty"
    assert result["pages"] == [] and result["current"] is None
    assert result["ugc_season"]["sections"] == []
    client.video_info.assert_called_once_with(BVID)


def test_out_of_range_never_selects_first_part():
    client = Mock(spec_set=["video_info"])
    client.video_info.return_value = ({"bvid": BVID, "pages": [{"cid": 1}]}, "3")
    with pytest.raises(Failure, match="P3") as exc:
        explore_single(client, BVID + "?p=3")
    assert exc.value.code == "INVALID_INPUT"
    client.video_info.assert_called_once_with(BVID + "?p=3")


@pytest.mark.parametrize(
    "error", [Failure("NETWORK_TIMEOUT"), Failure("RATE_LIMITED_412", retry_after_sec=60)]
)
def test_upstream_failure_propagates_without_retry(error):
    client = Mock(spec_set=["video_info"])
    client.video_info.side_effect = error
    with pytest.raises(Failure) as exc:
        explore_single(client, BVID)
    assert exc.value is error
    client.video_info.assert_called_once_with(BVID)
