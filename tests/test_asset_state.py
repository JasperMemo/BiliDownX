from copy import deepcopy

import pytest

from kilidown.core.asset_state import Verification, plan_assets


def asset(aid, kind, fmt, lang="", archive="A"):
    return {"archive_id": archive, "asset_id": aid, "kind": kind, "format": fmt, "lang": lang}


VIDEO = asset("v", "video", "mp4")
ZH = asset("zh", "subtitle", "srt", "zh-CN")
EN = asset("en", "subtitle", "srt", "en")
XML = asset("xml", "danmaku", "xml")
ASS = asset("ass", "danmaku", "ass")


def scan(rows, when=100, **errors):
    diagnostics = [
        {
            "asset_id": r["asset_id"],
            "archive_id": r["archive_id"],
            "kind": r["kind"],
            "reason": errors[r["asset_id"]],
        }
        for r in rows
        if r["asset_id"] in errors
    ]
    report = {
        "valid": not errors,
        "checked": len(rows),
        "invalid_asset_ids": list(errors),
        "diagnostics": diagnostics,
        "incremental": True,
        "deep": False,
        "reused": 0,
        "hashed": len(rows),
        "probed": 0,
    }
    return Verification(report, frozenset(r["asset_id"] for r in rows), when)


def project(rows, verification=None, expected=None, reachable=True, **kwargs):
    return plan_assets(
        "A", rows, expected=expected, root_reachable=reachable, verification=verification, **kwargs
    )


def test_missing_scan_or_incomplete_scope_never_verifies_primary():
    result = project([VIDEO], expected=[dict(EN, source_available=True)])
    assert result["items"][0]["state"] == "unverified"
    assert not result["unregistered"][0]["can_repair"]
    with pytest.raises(ValueError, match="scope"):
        Verification(scan([VIDEO, ZH]).report, frozenset({"v"}), 100)


def test_same_size_replacement_blocks_repair():
    rows = [dict(VIDEO, bytes=1024), ZH]
    result = project(
        rows, scan(rows, v="HASH_MISMATCH", zh="MISSING"), [dict(ZH, source_available=True)]
    )
    video, sub = result["items"]
    assert video["state"] == "hash_changed"
    assert video["diagnostic"] == "HASH_MISMATCH"
    assert video["checked_at"] == 100
    assert sub["state"] == "missing_at_path"
    assert sub["reason"] == "PRIMARY_UNVERIFIED"
    assert not any(i["can_repair"] for i in result["items"])


@pytest.mark.parametrize("reachable,state", [(False, "inaccessible"), (None, "unverified")])
def test_disconnect_then_rescan(reachable, state):
    rows = [VIDEO, ZH]
    offline = project(rows, scan(rows, v="MISSING", zh="IO_ERROR"), [ZH], reachable)
    assert all(i["state"] == state and not i["can_repair"] for i in offline["items"])
    assert offline["items"][0]["diagnostic"] == "MISSING"
    online = project(rows, scan(rows, when=200), [ZH])
    assert all(i["state"] == "verified" and i["checked_at"] == 200 for i in online["items"])


@pytest.mark.parametrize(
    "reason,state",
    [
        ("IO_ERROR", "inaccessible"),
        ("STREAM_INVALID", "stream_invalid"),
        ("SIZE_MISMATCH", "size_changed"),
        ("HASH_MISSING", "invalid"),
    ],
)
def test_failure_is_not_absence(reason, state):
    result = project([VIDEO], scan([VIDEO], v=reason))
    assert result["items"][0]["state"] == state
    assert not result["items"][0]["can_repair"]
    assert not result["has_manifest"]


def test_only_selected_subtitle_language_and_format():
    rows = [VIDEO, ZH, EN]
    expected = [ZH, dict(EN, source_available=True), dict(EN, format="vtt", source_available=False)]
    result = project(rows, scan(rows, en="MISSING"), expected)
    assert [i["action"] for i in result["items"]] == ["skip", "skip", "fetch_remote", "skip"]
    assert [i["lang"] for i in result["items"] if i["can_repair"]] == ["en"]
    (missing,) = result["unregistered"]
    assert missing["format"] == "vtt" and missing["reason"] == "SOURCE_UNAVAILABLE"
    assert missing["checked_at"] is None


def test_transcript_only_and_no_manifest():
    result = project([ZH], scan([ZH]), primary_asset_id="zh")
    assert result["primary_verified"]
    assert len(result["items"]) == 1
    assert result["unregistered"] == []


def test_archive_isolation_and_scan_scope():
    foreign = dict(VIDEO, archive_id="B", asset_id="other")
    rows = [foreign, VIDEO, dict(XML, archive_id="B")]
    expected = [dict(ASS, source_available=True), dict(EN, archive_id="B")]
    result = project(rows, scan([foreign]), expected)
    video, ass = result["items"]
    assert video["state"] == "unverified"
    assert ass["reason"] == "PRIMARY_UNVERIFIED"
    result = project(rows, scan(rows, other="MISSING"), expected)
    assert result["primary_verified"]
    assert result["unregistered"][0]["action"] == "fetch_remote"


@pytest.mark.parametrize("lang", [None, "", "und"])
def test_legacy_subtitle_requires_confirmation(lang):
    old = dict(ZH, lang=lang)
    if lang is None:
        del old["lang"]
    rows = [VIDEO, old]
    result = project(rows, scan(rows), [dict(ZH, source_available=True)])
    _, legacy, requested = result["items"]
    assert legacy["lang"] == "unknown"
    assert requested["lang"] == "zh-CN" and requested["state"] == "unregistered"
    assert legacy["action"] == requested["action"] == "confirm"


@pytest.mark.parametrize("registered", [False, True])
def test_ass_from_verified_xml_without_engine(monkeypatch, registered):
    def unexpected(*args, **kwargs):
        pytest.fail("planning started a process")

    monkeypatch.setattr("subprocess.Popen", unexpected)
    rows = [VIDEO, XML, ASS] if registered else [VIDEO, XML]
    verification = scan(rows, ass="MISSING") if registered else scan(rows)
    expected = [dict(ASS, source_available=False)]
    snapshot = deepcopy((rows, verification, expected))
    result = project(rows, verification, expected)
    assert (rows, verification, expected) == snapshot
    ass = result["items"][-1]
    assert ass["action"] == "derive_local" and ass["can_repair"]
    assert ass["source_asset_id"] == "xml"
    assert len(result["unregistered"]) == int(not registered)


def test_no_automatic_replacement_or_unverified_derivation():
    rows = [VIDEO, XML, ASS]
    result = project(rows, scan(rows, xml="HASH_MISMATCH", ass="MISSING"), [XML, ASS])
    _, xml, ass = result["items"]
    assert xml["action"] == "confirm"
    assert ass["reason"] == "SOURCE_UNKNOWN"
    assert not any(i["can_repair"] for i in result["items"])
