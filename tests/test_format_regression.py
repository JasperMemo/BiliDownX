"""Local packet and metadata checks. No playback or frame decoding."""

import json
import subprocess
from dataclasses import replace

import pytest

from kilidown.adapters.downloaders import binary
from kilidown.adapters.postprocess import inspect_media, mux_args, mux_media, plan_mux
from kilidown.domain import Failure


def sample(tmp_path, *, extra_audio=False, video="libx264"):
    path = tmp_path / "合成 source.mkv"
    args = [
        binary("ffmpeg"),
        "-nostdin",
        "-v",
        "error",
        "-n",
        "-f",
        "lavfi",
        "-i",
        "testsrc2=size=160x96:rate=25:duration=1",
        "-f",
        "lavfi",
        "-i",
        "sine=frequency=440:sample_rate=48000:duration=1",
        "-map",
        "0:v",
        "-map",
        "1:a",
        "-c:v",
        video,
        "-c:a:0",
        "aac",
        "-vf",
        "format=yuv420p10le,setparams=color_primaries=bt2020:color_trc=smpte2084:colorspace=bt2020nc",
        "-pix_fmt",
        "yuv420p10le",
        "-color_primaries",
        "bt2020",
        "-color_trc",
        "smpte2084",
        "-colorspace",
        "bt2020nc",
        "-color_range",
        "tv",
        "-metadata",
        "title=Kilidown",
        "-metadata:s:a:0",
        "language=eng",
    ]
    if extra_audio:
        args.extend(["-map", "1:a", "-c:a:1", "flac"])
    result = subprocess.run([*args, str(path)], check=False, capture_output=True, timeout=30)
    assert result.returncode == 0, result.stderr.decode(errors="replace")
    return inspect_media(path)


def packets(path):
    result = subprocess.run(
        [
            binary("ffprobe"),
            "-v",
            "error",
            "-protocol_whitelist",
            "file",
            "-show_packets",
            "-show_data_hash",
            "sha256",
            "-show_entries",
            "packet=stream_index,pts_time,duration_time,data_hash:format_tags=title,major_brand:stream_tags=language",
            "-of",
            "json",
            str(path),
        ],
        capture_output=True,
        check=True,
        timeout=30,
    )
    data = json.loads(result.stdout)
    tracks = [[] for _ in data["streams"]]
    for packet in data["packets"]:
        tracks[packet["stream_index"]].append(packet)
    return data, tracks


@pytest.mark.parametrize("container", ["mp4", "mov", "mkv"])
@pytest.mark.parametrize("extra_audio", [False, True], ids=["direct", "mixed"])
def test_mux(tmp_path, store, container, extra_audio):
    source = sample(tmp_path, extra_audio=extra_audio)
    target = tmp_path / ("result." + container)
    convert = extra_audio and container == "mov"
    plan = plan_mux(source, container, mode="playback" if convert else "preserve")
    assert not plan.requires_confirmation
    assert plan.editing_compatibility["status"] == "待验证"
    args = mux_args(plan, target)
    if convert:
        assert args[-7:-1] == ["-c:v", "copy", "-c:a:0", "copy", "-c:a:1", "aac"]
    else:
        assert args[-3:-1] == ["-c", "copy"]
    assert mux_media(plan, target, store, lambda _: None) == target
    out = inspect_media(target)
    assert out.video == source.video == "h264"
    assert out.tier == source.tier == (160, 96, 25, ("bt2020", "smpte2084", "bt2020nc", "tv"))
    assert out.pixel_format == source.pixel_format == "yuv420p10le"
    assert out.audio == (("aac", "aac") if convert else source.audio)
    assert abs(out.duration - source.duration) <= 0.05
    _, original = packets(source.path)
    data, tracks = packets(target)
    tags = data["format"]["tags"]
    assert tags["title"] == "Kilidown"
    assert tags.get("major_brand", "").strip() == {"mp4": "isom", "mov": "qt", "mkv": ""}[container]
    assert data["streams"][1]["tags"]["language"] == "eng"
    for old, new in zip(original, tracks, strict=True):
        if new is not tracks[-1] or not convert:
            assert [p["data_hash"] for p in old] == [p["data_hash"] for p in new]
    for track in tracks:
        start = min(float(p["pts_time"]) for p in track)
        end = max(float(p["pts_time"]) + float(p["duration_time"]) for p in track)
        assert abs(start) <= 0.05 and abs(end - 1) <= 0.06


def test_mode_selection(tmp_path):
    h264 = sample(tmp_path)
    selected = replace(h264, video="hevc")
    for different in [replace(h264, height=48), replace(h264, fps=24), replace(h264, color=())]:
        assert plan_mux(selected, alternatives=[different]).source == selected
    playback = plan_mux(selected, alternatives=[h264])
    assert playback.container == "mp4" and playback.source == h264
    assert plan_mux(selected, mode="preserve", alternatives=[h264]).source == selected
    with pytest.raises(Failure):
        plan_mux(replace(selected, audio=("flac",)), "mov", mode="preserve")


def test_confirmation_before_launch(tmp_path, store):
    source = sample(tmp_path, video="ffv1")
    plan = plan_mux(source, "mp4")
    assert plan.requires_confirmation
    target = tmp_path / "blocked.mp4"
    with pytest.raises(Failure, match="explicit confirmation"):
        mux_media(plan, target, store, lambda _: None)
    assert "libx264" in mux_args(plan, target, confirmed=True)
    assert source.path.exists() and not target.exists()


def test_failed_mux_keeps_source_and_destination(tmp_path, store):
    source = sample(tmp_path)
    plan = plan_mux(source)
    target = tmp_path / "result.mp4"
    target.write_bytes(b"existing")
    with pytest.raises(Failure) as error:
        mux_media(plan, target, store, lambda _: None)
    assert error.value.code == "ALREADY_EXISTS"
    assert target.read_bytes() == b"existing"
    source.path.write_bytes(b"broken local source")
    with pytest.raises(Failure) as error:
        mux_media(plan, tmp_path / "new.mp4", store, lambda _: None)
    assert error.value.code == "ENGINE_FAILED"
    assert source.path.read_bytes() == b"broken local source"
    assert list(tmp_path.glob("*.mp4")) == [target]


def test_metadata_mismatch_discards_staging_file(tmp_path, store):
    source = sample(tmp_path)
    original = source.path.read_bytes()
    stale = replace(source, color=("bt709", "bt709", "bt709", "tv"))
    with pytest.raises(Failure) as error:
        mux_media(plan_mux(stale, "mov"), tmp_path / "unverified.mov", store, lambda _: None)
    assert error.value.code == "VERIFY"
    assert source.path.read_bytes() == original
    assert not list(tmp_path.glob("*.mov"))
