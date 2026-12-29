"""Conversions consume local, verified inputs only. No second video mux."""

import io
import os
import xml.etree.ElementTree as ET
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
