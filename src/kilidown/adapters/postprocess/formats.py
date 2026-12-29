"""Conversions consume local, verified inputs only. Explicit local remuxing is independent of engine downloads."""

import io
import json
import os
import subprocess
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
from uuid import uuid4

from biliass import convert_to_ass
from defusedxml.ElementTree import fromstring
from PIL import Image

from kilidown.adapters.downloaders import binary, probe, run_tree, space
from kilidown.core.template import within
from kilidown.domain import Failure, require


def convert_cover(raw, extension):
    kind = {"jpg": "JPEG", "webp": "WEBP"}[extension]
    try:
        with Image.open(io.BytesIO(raw)) as image:
            require(0 < image.width * image.height <= 40000000, "VERIFY")
            out = io.BytesIO()
            image.convert("RGB").save(out, kind, quality=92)
        with Image.open(io.BytesIO(out.getvalue())) as check:
            require(check.format == kind, "VERIFY")
            check.verify()
        return out.getvalue()
    except OSError:
        raise Failure("VERIFY", "Invalid cover image") from None


def parse_xml(raw):
    root = fromstring(raw, forbid_dtd=True)
    require(root.tag == "i", "VERIFY", "Invalid danmaku XML")
    return root


def danmaku_ass(tree, dimensions):
    width = dimensions.get("width") or 1920
    height = dimensions.get("height") or 1080
    require(0 < width <= 8192 and 0 < height <= 8192, "VERIFY")
    require(any(node.get("p") and node.text for node in tree.findall("d")), "ASSET_UNAVAILABLE")
    # Send only already parsed XML to the renderer. Biliass expects an XML declaration.
    source = ET.tostring(tree, encoding="utf-8", xml_declaration=True).decode("utf8")
    result = convert_to_ass(
        source,
        width,
        height,
        input_format="xml",
        font_face="Microsoft YaHei",
        font_size=width / 40.0,
        duration_marquee=8.0,
        text_opacity=0.8,
    )
    require(
        result.startswith("[Script Info]")
        and "[V4+ Styles]" in result
        and "[Events]" in result
        and "\nDialogue:" in result,
        "VERIFY",
        "Invalid or empty ASS",
    )
    return result.encode("utf-8-sig")


def transcode_audio(source, work, codec, seconds, store, tick):
    require(codec in {"mp3", "flac"}, "INVALID_INPUT")
    source_info = probe(source, "audio_podcast", seconds)
    require(source_info["audio_codec"] == "aac", "VERIFY")
    # Conservative upper bound for a stereo PCM intermediate plus headroom.
    space(work, max(source.stat().st_size, int(source_info["duration_sec"] * 48000 * 2 * 3)))
    out = within(work, work / (uuid4().hex + "." + codec))
    encoding = (
        ["-c:a", "libmp3lame", "-q:a", "2"]
        if codec == "mp3"
        else ["-c:a", "flac", "-compression_level", "5"]
    )
    try:
        args = [
            binary("ffmpeg"),
            "-nostdin",
            "-loglevel",
            "error",
            "-n",
            "-protocol_whitelist",
            "file",
            "-i",
            str(source),
            "-map",
            "0:a:0",
            "-vn",
            "-map_metadata",
            "-1",
            *encoding,
            "-metadata",
            "comment=Transcoded from lossy AAC",
            str(out),
        ]
        run_tree(args, work, lambda _: tick("transcoding"), store)
        result = probe(out, "audio_podcast", seconds, audio_codec=codec)
        result.update(
            audio_policy="transcode", source_audio_codec="aac", source_lossy=True, lossless_source=False
        )
        target = within(work, work / ("transcoded." + codec))
        os.replace(out, target)
        return target, result
    finally:
        out.unlink(missing_ok=True)


@dataclass(frozen=True)
class MediaSource:
    path: Path
    video: str
    width: int
    height: int
    fps: Fraction
    pixel_format: str
    color: tuple[str, ...]
    audio: tuple[str, ...]
    duration: float

    @property
    def tier(self):
        return self.width, self.height, self.fps, self.color


def inspect_media(path):
    """Read stream headers only. Embedded subtitles require an explicit external workflow."""
    path = within(path.parent, path)
    require(path.is_file(), "PATH_INVALID")
    try:
        result = subprocess.run(
            [
                binary("ffprobe"),
                "-v",
                "error",
                "-protocol_whitelist",
                "file",
                "-show_streams",
                "-show_format",
                "-of",
                "json",
                str(path),
            ],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=30,
            check=True,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        data = json.loads(result.stdout)
        streams = data["streams"]
        videos = [s for s in streams if s["codec_type"] == "video"]
        audio = tuple(s["codec_name"] for s in streams if s["codec_type"] == "audio")
        require(
            len(videos) == 1 and audio and len(streams) == 1 + len(audio),
            "INVALID_INPUT",
            "Expected one video and audio tracks only",
        )
        video = videos[0]
        color = tuple(
            video.get(k, "") for k in ("color_primaries", "color_transfer", "color_space", "color_range")
        )
        source = MediaSource(
            path,
            video["codec_name"],
            video["width"],
            video["height"],
            Fraction(video["avg_frame_rate"]),
            video["pix_fmt"],
            color,
            audio,
            float(data["format"]["duration"]),
        )
        require(source.fps > 0 and 0 < source.duration < float("inf"), "VERIFY")
        return source
    except OSError, subprocess.SubprocessError, KeyError, ValueError, TypeError, ZeroDivisionError:
        raise Failure("VERIFY", "Cannot read media headers") from None


@dataclass(frozen=True)
class MuxPlan:
    source: MediaSource
    container: str
    video: str
    audio: tuple[str, ...]

    @property
    def requires_confirmation(self):
        return self.video != "copy"

    @property
    def editing_compatibility(self):
        return {
            "status": "待验证",
            "container": self.container,
            "video": self.source.video if self.video == "copy" else "h264",
            "audio": tuple(
                codec if action == "copy" else action
                for codec, action in zip(self.source.audio, self.audio, strict=True)
            ),
            "note": "请在目标剪辑软件核验导入、拖动、音轨识别与 HDR 显色。",
        }


def plan_mux(source, container=None, *, mode="playback", alternatives=()):
    """Alternatives must belong to the same item and platform quality tier."""
    require(mode in {"playback", "preserve"})
    if container is None:
        container = "mp4" if mode == "playback" else "mkv"
    require(container in {"mp4", "mov", "mkv"})
    if mode == "playback" and container == "mp4":
        source = next(
            (
                candidate
                for candidate in (source, *alternatives)
                if candidate.tier == source.tier
                and candidate.pixel_format == source.pixel_format
                and candidate.video == "h264"
                and candidate.audio == ("aac",) * len(source.audio)
            ),
            source,
        )

    # Unknown combinations get a copy attempt, never a speculative conversion.
    incompatible_video = {"mov": {"vp8", "vp9", "av1", "ffv1"}, "mp4": {"vp8", "ffv1"}, "mkv": set()}
    incompatible_audio = {
        "mov": {"flac", "opus", "vorbis"},
        "mp4": {"wmav2", "adpcm_ima_wav"},
        "mkv": set(),
    }
    video = "libx264" if source.video in incompatible_video[container] else "copy"
    audio = tuple("aac" if codec in incompatible_audio[container] else "copy" for codec in source.audio)
    require(
        mode != "preserve" or (video == "copy" and all(a == "copy" for a in audio)),
        "INVALID_INPUT",
        "Choose a compatible container to retain original streams",
    )
    return MuxPlan(source, container, video, audio)


def mux_args(plan, output, *, confirmed=False):
    require(
        not plan.requires_confirmation or confirmed is True,
        "INVALID_INPUT",
        "Video encoding requires explicit confirmation",
    )
    require(output.suffix.lower() == "." + plan.container)
    require(plan == plan_mux(plan.source, plan.container), "INVALID_INPUT")
    args = [
        binary("ffmpeg"),
        "-nostdin",
        "-v",
        "error",
        "-xerror",
        "-n",
        "-protocol_whitelist",
        "file",
        "-i",
        str(plan.source.path),
        "-map",
        "0:v:0",
        "-map",
        "0:a",
    ]
    if plan.video == "copy" and all(a == "copy" for a in plan.audio):
        args.extend(["-c", "copy"])
    else:
        args.extend(["-c:v", plan.video])
        for index, action in enumerate(plan.audio):
            args.extend([f"-c:a:{index}", action])
    return [*args, str(output)]


def mux_media(plan, target, store, tick, *, confirmed=False):
    """Stage beside the destination and publish by non-overwriting Windows rename."""
    target = within(target.parent, target)
    require(not target.exists(), "ALREADY_EXISTS")
    staged = target.with_name(uuid4().hex + target.suffix)
    args = mux_args(plan, staged, confirmed=confirmed)
    source = plan.source
    space(target.parent, source.path.stat().st_size)
    try:
        run_tree(args, target.parent, lambda _: tick("muxing"), store)
        output = inspect_media(staged)
        expected = plan.editing_compatibility
        require(output.video == expected["video"] and output.audio == expected["audio"], "VERIFY")
        require(
            output.tier == source.tier and output.pixel_format == source.pixel_format,
            "VERIFY",
            "Video dimensions, frame rate, color flags or pixel format changed",
        )
        require(abs(output.duration - source.duration) <= 0.1, "VERIFY")
        try:
            staged.rename(target)
        except FileExistsError:
            raise Failure("ALREADY_EXISTS") from None
        return target
    finally:
        staged.unlink(missing_ok=True)
