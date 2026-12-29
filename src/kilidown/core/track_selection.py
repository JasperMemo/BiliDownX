"""Pure planning for server-owned snapshots and already inspected DASH options."""

from collections.abc import Iterable
from dataclasses import asdict, dataclass
from typing import Literal

from kilidown.adapters.downloaders.capabilities import capabilities_for
from kilidown.core.track_options import Target, TrackOption, select_tracks
from kilidown.domain import digest
from kilidown.schemas import TrackConstraints, TrackSelectionSnapshot


class TrackSelectionBlocked(ValueError):
    """The caller must stop before starting the downloader or reusing fragments."""


@dataclass(frozen=True)
class TrackPlan:
    engine: str
    version: str
    snapshot: TrackSelectionSnapshot
    video: TrackOption
    audio: TrackOption | None
    losses: tuple[tuple[str, object, object], ...]
    transcode_to: str | None


def _target(choice: TrackConstraints) -> Target:
    return Target(
        codec=choice.codec,
        height=choice.height,
        frame_rate=choice.fps,
        dynamic_range=choice.dynamic_range,
        audio_codec=choice.audio_codec,
        audio_id=choice.audio_id,
    )


def plan_tracks(
    snapshot: TrackSelectionSnapshot,
    options: Iterable[TrackOption],
    *,
    engine: str,
    version: str,
    media_key: tuple[str, int],
    account_key: str,
    resume_fingerprint: str | None = None,
    transcode_to: Literal["aac", "mp3", "flac"] | None = None,
) -> TrackPlan:
    """Replan on each refresh or engine change. Persist the returned bound snapshot.

    Pass the checkpoint fingerprint only when reusing fragments. A fresh download
    may bind a new fingerprint after rechecking the original authorized order.
    """
    if media_key != (snapshot.bvid, snapshot.cid) or account_key != snapshot.account_key:
        raise TrackSelectionBlocked("Media or account identity changed")
    if transcode_to is not None and (
        not snapshot.allow_transcode or transcode_to not in ("aac", "mp3", "flac")
    ):
        raise TrackSelectionBlocked("Audio transcode requires explicit confirmation")

    options = tuple(options)
    fallbacks = () if snapshot.strict else tuple(map(_target, snapshot.confirmed_fallbacks))
    try:
        selection = select_tracks(options, _target(snapshot), fallbacks=fallbacks, media_key=media_key)
    except ValueError as exc:
        raise TrackSelectionBlocked(str(exc)) from exc
    if selection is None:
        raise TrackSelectionBlocked("No authorized track combination matches the current media")

    engine = "yt_dlp" if engine == "yt-dlp" else engine
    capabilities = capabilities_for(engine, version)
    video, audio = selection.video, selection.audio
    required = {
        "codec": (snapshot.codec, capabilities.exact_codec),
        "height": (snapshot.height, capabilities.exact_height),
        "fps": (snapshot.fps, capabilities.exact_fps),
        "dynamic_range": (snapshot.dynamic_range, capabilities.exact_hdr),
        "audio": (audio, capabilities.independent_audio),
    }
    unsupported = [
        key for key, (value, supported) in required.items() if value is not None and not supported
    ]
    if unsupported:
        raise TrackSelectionBlocked(f"{engine} {version} cannot enforce: {', '.join(unsupported)}")

    fingerprint = digest(
        {
            "selection": snapshot.model_dump(
                mode="json", exclude={"resume_fingerprint", "observed_range"}
            ),
            "engine": engine,
            "version": version,
            "video": asdict(video),
            "audio": asdict(audio) if audio else None,
            "transcode_to": transcode_to,
        }
    )
    if resume_fingerprint is not None and (
        resume_fingerprint != fingerprint or snapshot.resume_fingerprint != fingerprint
    ):
        raise TrackSelectionBlocked("Resume fingerprint mismatch")
    # A choice made without a range filter can still lose observed HDR on refresh.
    if snapshot.dynamic_range is None and snapshot.observed_range not in (
        None,
        "SDR",
        video.dynamic_range,
    ):
        raise TrackSelectionBlocked("Refresh would lose previously observed HDR")
    bound = snapshot.model_copy(
        update={"resume_fingerprint": fingerprint, "observed_range": video.dynamic_range}
    )
    return TrackPlan(engine, version, bound, video, audio, selection.losses, transcode_to)
