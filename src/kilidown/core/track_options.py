"""Track evidence and selection within one inspected media part."""

import re
from dataclasses import dataclass, fields
from fractions import Fraction
from math import ceil

SIZE_HINT = "同一清晰度下，不同编码的文件大小可能差很多。文件更大，画面未必更清晰。"

_CODECS = {
    "AVC": ("avc", "avc1", "avc3", "h264", "h.264"),
    "HEVC": ("hevc", "hev1", "hvc1", "h265", "h.265"),
    "AV1": ("av1", "av01"),
    "AAC": ("aac", "mp4a"),
    "FLAC": ("flac",),
    "E-AC-3": ("ec-3", "eac3", "e-ac-3"),
    "AC-3": ("ac-3", "ac3"),
    "Opus": ("opus",),
}


def _positive(value):
    if re.fullmatch(r"[0-9]{1,18}", str(value)):
        return int(value) or None


def _positive_fraction(value):
    text = str(value)
    if not re.fullmatch(r"[0-9]{1,10}(?:[./][0-9]{1,10})?", text):
        return None
    if int(text.partition("/")[2] or 1) == 0:
        return None
    number = Fraction(text)
    return number if number > 0 else None


def track_evidence(raw):
    """Whitelist DASH values, including the legacy codecs field consumed by inspect."""
    codecs = raw.get("codecs") or raw.get("codec")
    if not isinstance(codecs, str) or not re.fullmatch(r"[a-zA-Z0-9.-]{1,64}", codecs):
        codecs = None
    dynamic = raw.get("dynamic_range") or raw.get("dynamicRange")
    if dynamic not in ("SDR", "HDR", "HDR10", "HDR10+", "HLG", "PQ", "DV", "Dolby Vision"):
        dynamic = None
    rate = raw.get("frame_rate") or raw.get("frameRate")
    if raw.get("variable_frame_rate") or raw.get("variableFrameRate") or raw.get("vfr"):
        rate = None
    result = {key: _positive(raw.get(key)) for key in ("id", "width", "height", "bandwidth")}
    result["codecs"] = codecs
    extra = {
        "frame_rate": str(rate) if _positive_fraction(rate) else None,
        "dynamic_range": dynamic,
        "size_bytes": _positive(raw.get("size_bytes") or raw.get("bytes") or raw.get("size")),
        "average_total_bitrate": _positive(
            raw.get("average_total_bitrate") or raw.get("averageTotalBitrate")
        ),
        "sample_rate": _positive(raw.get("sample_rate") or raw.get("audioSamplingRate")),
        "channels": _positive(raw.get("channels")),
        "bit_depth": _positive(raw.get("bit_depth")),
    }
    return result | {key: value for key, value in extra.items() if value is not None}


@dataclass(frozen=True)
class TrackOption:
    type: str
    id: int | None
    codec: str | None
    width: int | None = None
    height: int | None = None
    frame_rate: str | None = None
    dynamic_range: str | None = None
    bandwidth: int | None = None
    size_bytes: int | None = None
    estimated: bool = False
    sample_rate: int | None = None
    channels: int | None = None
    bit_depth: int | None = None

    def audio_label(self, output_codec=None):
        source = self.codec or "未知"
        if output_codec and output_codec != source:
            return f"{source} → {output_codec}（转码）"
        return source


def track_options(tracks, duration_sec=None):
    options = []
    duration = _positive_fraction(duration_sec)
    for raw in tracks:
        kind = raw.get("type")
        if kind not in ("video", "audio"):
            continue
        evidence = track_evidence(raw)
        code = (evidence.pop("codecs") or "").lower()
        codec = next(
            (
                name
                for name, aliases in _CODECS.items()
                if code in aliases or code.split(".")[0] in aliases
            ),
            None,
        )
        total = evidence.pop("average_total_bitrate", None)
        if not evidence.get("size_bytes") and total and duration:
            evidence.update(size_bytes=ceil(total * duration / 8), estimated=True)
        options.append(TrackOption(kind, codec=codec, **evidence))
    return tuple(options)


@dataclass(frozen=True)
class Target:
    quality: int | None = None
    width: int | None = None
    height: int | None = None
    frame_rate: str | None = None
    codec: str | None = None
    dynamic_range: str | None = None
    audio_codec: str | None = None
    audio_id: int | None = None


@dataclass(frozen=True)
class Selection:
    video: TrackOption
    audio: TrackOption | None
    authorized_order: tuple[Target, ...]
    losses: tuple[tuple[str, object, object], ...]
    media_key: tuple[str, int] | None

    def refresh(self, options, *, media_key):
        """Only replay the frozen combinations for the original (bvid, cid)."""
        if self.media_key is None or self.media_key != media_key:
            return None
        target, *fallbacks = self.authorized_order
        return select_tracks(options, target, fallbacks=fallbacks, media_key=media_key)


def select_tracks(options, target, *, fallbacks=(), media_key=None):
    """Pass the same frozen order on refresh. Each fallback is a complete authorized combination."""
    options = tuple(options)
    order = (target, *fallbacks)
    dimensions = [field.name for field in fields(target) if getattr(target, field.name) is not None]
    for candidate in order:
        if any(getattr(candidate, key) is None for key in dimensions):
            raise ValueError("A fallback must specify every requested dimension")
        if candidate.frame_rate is not None and not _positive_fraction(candidate.frame_rate):
            raise ValueError("Invalid frame rate")

    for candidate in order:
        video = next(
            (track for track in options if track.type == "video" and _matches_video(track, candidate)),
            None,
        )
        if video is None:
            continue
        audio = None
        if candidate.audio_codec is not None or candidate.audio_id is not None:
            audio = next(
                (
                    track
                    for track in options
                    if track.type == "audio"
                    and candidate.audio_codec in (None, track.codec)
                    and candidate.audio_id in (None, track.id)
                ),
                None,
            )
            if audio is None:
                continue
        losses = tuple(
            (key, getattr(target, key), getattr(candidate, key))
            for key in dimensions
            if _constraint(target, key) != _constraint(candidate, key)
        )
        return Selection(video, audio, order, losses, media_key)
    return None


def _constraint(target, key):
    value = getattr(target, key)
    return Fraction(str(value)) if key == "frame_rate" else value


def _matches_video(track, target):
    if target.quality not in (None, track.id):
        return False
    if target.frame_rate is not None and (
        not track.frame_rate or Fraction(track.frame_rate) != _constraint(target, "frame_rate")
    ):
        return False
    return all(
        getattr(target, key) in (None, getattr(track, key))
        for key in ("width", "height", "codec", "dynamic_range")
    )


def codec_hint(codecs, purpose="play", *, hevc_supported=False, manual=None):
    if manual:
        return f"手动偏好 {manual}" if manual in codecs else "本次未返回手动选择的编码"
    if purpose == "space" and hevc_supported and "HEVC" in codecs:
        return "同档优先考虑 HEVC"
    if "AVC" in codecs:
        return "分享或兼容性未知时优先考虑 AVC"
    return "请先确认目标软件支持所选编码"
