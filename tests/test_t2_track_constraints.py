import socket
import subprocess

import pytest
from pydantic import ValidationError

from kilidown.adapters.downloaders.capabilities import EngineCapabilities, capabilities_for
from kilidown.core.track_options import track_options
from kilidown.core.track_selection import TrackSelectionBlocked, plan_tracks
from kilidown.schemas import PresetConfig, Request, TrackSelectionSnapshot

MEDIA = ("BVsynthetic", 17)
CONTEXT = {"engine": "yt_dlp", "version": "2026.12.12", "media_key": MEDIA, "account_key": "account-a"}
VIDEO = {
    "type": "video",
    "id": 80,
    "codecs": "hev1",
    "height": 1080,
    "frame_rate": "60000/1001",
    "dynamic_range": "HDR10",
}
AUDIO = {"type": "audio", "id": 30280, "codecs": "mp4a.40.2"}
OPTIONS = track_options([VIDEO, AUDIO])
LOW = track_options([VIDEO | {"id": 64, "height": 720, "dynamic_range": "SDR"}, AUDIO])


def snapshot(**changes):
    fields = {
        "schema_version": 1,
        "bvid": MEDIA[0],
        "cid": MEDIA[1],
        "account_key": "account-a",
        "codec": "HEVC",
        "height": 1080,
        "audio_codec": "AAC",
        "audio_id": 30280,
    }
    return TrackSelectionSnapshot.model_validate(fields | changes)


def test_round_trip_and_legacy_replay():
    choice = snapshot(fps="60000/1001", dynamic_range="HDR10")
    assert TrackSelectionSnapshot.model_validate_json(choice.model_dump_json()) == choice
    legacy = {"inputs": ["BVsynthetic"], "preset": "archive_1080p"}
    assert Request.model_validate(legacy).model_dump(exclude_unset=True) == legacy
    assert PresetConfig.model_validate({}).engine == "yutto"
    with pytest.raises(ValidationError):
        Request.model_validate(legacy | {"track_selection": choice.model_dump()})


@pytest.mark.parametrize(
    "changes",
    [
        {"schema_version": 2},
        {"fps": "1/0"},
        {"fps": "0"},
        {"strict": "false"},
        {"confirmed_fallbacks": [{"height": 720}]},
    ],
)
def test_invalid_choice(changes):
    with pytest.raises(ValidationError):
        snapshot(**changes)


@pytest.mark.parametrize("engine,version", [("yutto", "2.3.1"), ("yt-dlp", "2026.12.12")])
def test_neither_engine_guarantees_fractional_fps_or_hdr(engine, version):
    context = CONTEXT | {"engine": engine, "version": version}
    with pytest.raises(TrackSelectionBlocked, match="fps.*dynamic_range"):
        plan_tracks(snapshot(fps="60000/1001", dynamic_range="HDR10"), OPTIONS, **context)
    assert capabilities_for(engine, "unknown") == EngineCapabilities()
    with pytest.raises(TrackSelectionBlocked, match="cannot enforce"):
        plan_tracks(snapshot(), OPTIONS, **(context | {"version": "unknown"}))


def test_switch_rechecks_engine_and_quality():
    bound = plan_tracks(snapshot(), OPTIONS, **CONTEXT).snapshot
    switched = CONTEXT | {"engine": "yutto", "version": "2.3.1"}
    with pytest.raises(TrackSelectionBlocked, match="cannot enforce"):
        plan_tracks(bound, OPTIONS, **switched)
    with pytest.raises(TrackSelectionBlocked, match="No authorized"):
        plan_tracks(bound, LOW, **switched)


@pytest.mark.parametrize("dynamic", ["SDR", None])
def test_refresh_lost_hdr(dynamic):
    refreshed = track_options([VIDEO | {"dynamic_range": dynamic}, AUDIO])
    with pytest.raises(TrackSelectionBlocked, match="No authorized"):
        plan_tracks(snapshot(dynamic_range="HDR10", strict=False), refreshed, **CONTEXT)
    bound = plan_tracks(snapshot(), OPTIONS, **CONTEXT).snapshot
    with pytest.raises(TrackSelectionBlocked, match="observed HDR"):
        plan_tracks(bound, refreshed, **CONTEXT)


def test_only_confirmed_combinations_and_transcode():
    fallback = {"codec": "HEVC", "height": 720, "audio_codec": "AAC", "audio_id": 30280}
    choice = snapshot(confirmed_fallbacks=[fallback])
    with pytest.raises(TrackSelectionBlocked):
        plan_tracks(choice, LOW, **CONTEXT)
    relaxed = snapshot(strict=False, confirmed_fallbacks=[fallback])
    with pytest.raises(TrackSelectionBlocked, match="confirmation"):
        plan_tracks(relaxed, LOW, transcode_to="mp3", **CONTEXT)
    with pytest.raises(TrackSelectionBlocked, match="No authorized"):
        plan_tracks(relaxed, track_options([VIDEO | {"height": 480}, AUDIO]), **CONTEXT)
    confirmed = snapshot(strict=False, confirmed_fallbacks=[fallback], allow_transcode=True)
    plan = plan_tracks(confirmed, LOW, transcode_to="mp3", **CONTEXT)
    assert plan.losses == (("height", 1080, 720),)
    assert plan.audio.id == 30280 and plan.transcode_to == "mp3"
    assert TrackSelectionSnapshot.model_validate_json(plan.snapshot.model_dump_json()) == plan.snapshot


@pytest.mark.parametrize("changes", [{"account_key": "account-b"}, {"media_key": ("BVsynthetic", 18)}])
def test_scope_is_checked_before_replay(changes):
    with pytest.raises(TrackSelectionBlocked, match="identity"):
        plan_tracks(snapshot(), OPTIONS, **(CONTEXT | changes))


@pytest.mark.parametrize(
    "changes",
    [
        {"codecs": "avc1"},
        {"height": 720},
        {"dynamic_range": "SDR"},
        {"id": 120},
    ],
)
def test_resume_binds_actual_tracks_even_for_unconstrained_dimensions(changes):
    choice = snapshot(codec=None, height=None)
    bound = plan_tracks(choice, OPTIONS, **CONTEXT).snapshot
    fingerprint = bound.resume_fingerprint
    assert fingerprint and len(fingerprint) == 64
    assert plan_tracks(bound, OPTIONS, resume_fingerprint=fingerprint, **CONTEXT).snapshot == bound
    with pytest.raises(TrackSelectionBlocked, match="fingerprint"):
        plan_tracks(
            bound, track_options([VIDEO | changes, AUDIO]), resume_fingerprint=fingerprint, **CONTEXT
        )


def test_planning_is_offline(monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("Unexpected network or external process")

    monkeypatch.setattr(socket, "socket", forbidden)
    monkeypatch.setattr(socket, "getaddrinfo", forbidden)
    monkeypatch.setattr(subprocess, "Popen", forbidden)
    plan = plan_tracks(snapshot(), OPTIONS, **CONTEXT)
    assert plan.video.codec == "HEVC" and plan.audio.codec == "AAC"
    with pytest.raises(TrackSelectionBlocked):
        plan_tracks(plan.snapshot, LOW, **CONTEXT)
