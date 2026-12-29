import json
import subprocess
from dataclasses import asdict, replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from kilidown.adapters.bilibili import Bili
from kilidown.core.track_options import SIZE_HINT, Target, codec_hint, select_tracks, track_options

VIDEO = {
    "type": "video",
    "id": 120,
    "width": 3840,
    "height": 2160,
    "frameRate": "30/1",
    "codecs": "hev1.1.6.L153",
    "dynamicRange": "HDR",
    "bandwidth": 9000000,
    "bytes": 12345,
    "averageTotalBitrate": 8000000,
    "baseUrl": "https://secret/path?token=secret",
    "Cookie": "secret",
}
AAC = {"type": "audio", "id": 30280, "codecs": "mp4a.40.2", "bandwidth": 128000}
FLAC = {"type": "audio", "id": 30251, "codecs": "fLaC", "audioSamplingRate": "96000", "bit_depth": 24}


def test_normal_response_tracks_and_independent_audio():
    dash = {
        "video": [VIDEO],
        "audio": [AAC],
        "dolby": {"audio": [{"id": 30250, "codecs": "ec-3", "channels": 6}]},
        "flac": {"audio": FLAC},
    }
    client = Bili(None, session=Mock())
    client.signed = Mock(return_value={"dash": dash, "accept_quality": [125, 120]})
    formats = client.formats(SimpleNamespace(bvid="BV1xx411c7mD", cid=42))
    client.signed.assert_called_once()
    assert formats["available_qualities"] == [120]
    assert formats["advertised_qualities"] == [125, 120]
    assert "secret" not in json.dumps(formats)
    video, aac, dolby, flac = track_options(formats["tracks"], 10)
    assert (video.width, video.height, video.frame_rate) == (3840, 2160, "30/1")
    assert (video.codec, video.dynamic_range, video.bandwidth) == ("HEVC", "HDR", 9000000)
    assert video.size_bytes == 12345 and not video.estimated
    assert aac.audio_label("FLAC") == "AAC → FLAC（转码）"
    assert (dolby.codec, dolby.channels) == ("E-AC-3", 6)
    assert (flac.codec, flac.sample_rate, flac.bit_depth) == ("FLAC", 96000, 24)
    assert "identity" not in asdict(video)
    poisoned = VIDEO | {
        "codecs": "https://secret",
        "frameRate": "cookie=secret",
        "dynamicRange": "secret",
    }
    assert "secret" not in repr(track_options([poisoned]))


def test_strict_quality_fps_hdr_and_missing_flac():
    tracks = track_options([VIDEO, AAC])
    target = Target(quality=120, frame_rate="30", dynamic_range="HDR", audio_codec="AAC")
    assert select_tracks(tracks, target).audio.id == 30280
    assert select_tracks(tracks, replace(target, frame_rate="120")) is None
    assert select_tracks(tracks, replace(target, audio_codec="FLAC")) is None
    assert select_tracks(tracks, replace(target, width=7680)) is None
    for change in [{"id": 80}, {"dynamicRange": "SDR"}, {"dynamicRange": None}]:
        assert select_tracks(track_options([VIDEO | change, AAC]), target) is None


@pytest.mark.parametrize("rate", ["VFR", "0/0", "30/00", None, "unknown", "0"])
def test_unknown_rate(rate):
    tracks = track_options([VIDEO | {"frameRate": rate}])
    assert tracks[0].frame_rate is None
    assert select_tracks(tracks, Target(frame_rate="30")) is None


def test_fraction_and_variable_rate():
    tracks = track_options([VIDEO | {"frameRate": "120000/1001"}, VIDEO | {"variableFrameRate": True}])
    assert tracks[1].frame_rate is None
    assert select_tracks(tracks, Target(frame_rate="120")) is None
    assert select_tracks(tracks, Target(frame_rate="120000/1001")).video == tracks[0]


def test_explicit_fallback_order_and_refresh():
    target = Target(quality=120, frame_rate="60", codec="AV1", dynamic_range="HDR", audio_codec="FLAC")
    first = replace(target, frame_rate="30", codec="HEVC", audio_codec="AAC")
    second = replace(first, codec="AVC", dynamic_range="SDR")
    avc = VIDEO | {"codecs": "avc1", "dynamicRange": "SDR"}
    tracks = track_options([avc, VIDEO, AAC])
    media_key = ("BV1xx411c7mD", 42)
    result = select_tracks(tracks, target, fallbacks=(first, second), media_key=media_key)
    assert result.video.codec == "HEVC"
    assert result.authorized_order == (target, first, second)
    assert result.losses == (
        ("frame_rate", "60", "30"),
        ("codec", "AV1", "HEVC"),
        ("audio_codec", "FLAC", "AAC"),
    )
    assert result.refresh(tracks, media_key=("BV1xx411c7mD", 43)) is None
    refreshed = result.refresh(track_options([avc, AAC]), media_key=media_key)
    assert ("dynamic_range", "HDR", "SDR") in refreshed.losses
    outside = track_options([VIDEO | {"dynamicRange": "SDR"}, AAC])
    assert result.refresh(outside, media_key=media_key) is None
    with pytest.raises(ValueError):
        select_tracks(tracks, target, fallbacks=(replace(first, dynamic_range=None),))


def test_size_evidence_and_purpose():
    tracks = track_options([AAC, AAC | {"average_total_bitrate": 801}, VIDEO | {"codecs": "av01"}], 10)
    assert tracks[0].size_bytes is None
    assert tracks[1].size_bytes == 1002 and tracks[1].estimated
    assert tracks[2].codec == "AV1"
    assert track_options([AAC | {"average_total_bitrate": 801}])[0].size_bytes is None
    codecs = ["HEVC", "AVC", "AV1"]
    assert "AVC" in codec_hint(codecs)
    assert "AVC" in codec_hint(codecs, "space")
    assert "HEVC" in codec_hint(codecs, "space", hevc_supported=True)
    assert "AV1" in codec_hint(codecs, "space", hevc_supported=True, manual="AV1")
    assert SIZE_HINT == "同一清晰度下，不同编码的文件大小可能差很多。文件更大，画面未必更清晰。"


def test_frontend():
    script = Path(__file__).resolve().parents[1] / "web/features/tracks/tracks.test.mjs"
    subprocess.run(["node", "--test", script], check=True, timeout=20)
