from fractions import Fraction
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from kilidown.domain import normalize

Builtin = Literal["archive_1080p", "archive_4k", "audio_podcast", "ai_transcript"]
Preset = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_-]{0,47}$")]
Engine = Literal["yutto", "yt_dlp"]
Action = Literal["pause", "resume", "cancel", "retry_failed"]
DEFAULT_TEMPLATE = "{uploader}/{year}/{pubdate}_{title}"
PRESETS = {
    "archive_1080p": {"mode": "video", "quality": 80, "container": "mp4"},
    "archive_4k": {"mode": "video", "quality": 120, "container": "mkv"},
    "ai_transcript": {"mode": "assets_only", "quality": None, "container": None},
    "audio_podcast": {"mode": "audio_only", "quality": None, "container": "m4a"},
}


class DTO(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)


class Assets(DTO):
    cover: Literal["none", "jpg", "webp"] | bool = "jpg"
    subtitles: Literal["none", "srt"] | bool = True
    danmaku: Literal["none", "xml", "ass", "both"] | bool = "none"
    metadata_json: bool = True
    nfo: bool = True

    def effective(self):
        values = self.model_dump()
        for key, default in (("cover", "jpg"), ("danmaku", "xml"), ("subtitles", "srt")):
            if isinstance(values[key], bool):
                values[key] = default if values[key] else "none"
        return values


class FormatOverride(DTO):
    audio_codec: Literal["aac", "mp3", "flac"] | None = None
    audio_policy: Literal["copy", "transcode"] | None = None


class PresetConfig(DTO):
    base: Builtin = "archive_1080p"
    engine: Engine = "yutto"
    root_id: str = Field(default="default", pattern=r"^[\w-]{1,48}$")
    naming_template: str = Field(default=DEFAULT_TEMPLATE, min_length=1, max_length=180)
    assets: Assets = Field(default_factory=Assets)
    format: FormatOverride = Field(default_factory=FormatOverride)


class Overrides(DTO):
    engine: Engine | None = None
    root_id: str | None = None
    naming_template: str | None = None
    assets: Assets = Field(default_factory=Assets)
    format: FormatOverride = Field(default_factory=FormatOverride)


RequestKey = Annotated[str, Field(pattern=r"^[A-Za-z0-9_.:-]{1,128}$")]


class Request(Overrides):
    inputs: list[str] = Field(min_length=1, max_length=10)
    preset: Preset = "archive_1080p"
    idempotency_key: RequestKey | None = None

    def checked(self):
        self.inputs = [normalize(v) for v in self.inputs]
        return self


class Result(DTO):
    status: str
    job_id: str | None = None
    idempotency_key: str | None = None
    accepted_inputs: int | None = None
    counts: dict[str, int] | None = None
    items: list[dict[str, Any]] | None = None
    assets: list[dict[str, Any]] | None = None
    worker_state: str | None = None
    wait_expired: bool | None = None
    data: dict[str, Any] | None = None
    errors: list[dict] | None = None
    warnings: list[dict] | None = None
    progress_percent: float | None = None
    downloaded_bytes: int | None = None
    job_resource_uri: str | None = None
    poll_after_sec: int | None = None
    background_guarantee: str | None = None
    desired_state: str | None = None
    action: str | None = None
    dedup_hit: bool | None = None
    resolution_complete: bool | None = None
    rate_limit_state: str | None = None
    cooldown_until: float | None = None
    jobs: list[dict] | None = None
    entries: list[dict] | None = None
    total: int | None = None
    next_cursor: int | None = None
    presets: list[dict] | None = None
    default_preset_id: str | None = None
    authenticated: bool | None = None
    vip_status: str | None = None
    available_qualities: list[int] | None = None
    available_subtitle_langs: list[str] | None = None
    bvid: str | None = None
    cid: int | None = None
    title: str | None = None
    uploader: str | None = None
    source_kind: str | None = None
    already_archived: bool | None = None
    root_id: str | None = None
    preset: Preset | None = None
    inputs: list[str] | None = None
    naming_template: str | None = None
    preview: str | None = None
    effective: dict[str, Any] | None = None
    valid: bool | None = None
    checked: int | None = None
    hashed: int | None = None
    reused: int | None = None
    probed: int | None = None
    invalid_asset_ids: list[str] | None = None
    diagnostics: list[dict] | None = None
    deep: bool | None = None
    incremental: bool | None = None
    max_items: int | None = None
    source_kinds: list[str] | None = None
    canonical_url: str | None = None
    p_index: int | None = None
    duration_sec: int | None = None
    pubdate: str | None = None
    advertised_qualities: list[int] | None = None
    available_codecs: list[str] | None = None
    subtitle_error: dict | None = None
    username_masked: str | None = None
    last_verified_at: float | None = None
    refresh_capable: bool | None = None
    engines: dict[str, str] | None = None
    disk_free_bytes: int | None = None
    wbi_ready: bool | None = None

    @classmethod
    def from_payload(cls, payload):
        obj = {"status": "ok", **payload}
        extra = {k: obj.pop(k) for k in tuple(obj) if k not in cls.model_fields}
        if extra:
            obj["data"] = extra
        return cls.model_validate(obj)


DynamicRange = Literal["SDR", "HDR", "HDR10", "HDR10+", "HLG", "PQ", "DV", "Dolby Vision"]


class TrackConstraints(DTO):
    model_config = ConfigDict(frozen=True, strict=True)

    codec: Literal["AVC", "HEVC", "AV1"] | None = None
    height: int | None = Field(default=None, gt=0)
    fps: str | None = Field(default=None, pattern=r"^[0-9]{1,10}(?:[./][0-9]{1,10})?$")
    dynamic_range: DynamicRange | None = None
    audio_codec: Literal["AAC", "FLAC", "E-AC-3", "AC-3", "Opus"] | None = None
    audio_id: int | None = Field(default=None, gt=0)

    @model_validator(mode="after")
    def check_constraints(self):
        if all(getattr(self, key) is None for key in TrackConstraints.model_fields):
            raise ValueError("At least one track constraint is required")
        if self.fps and (int(self.fps.partition("/")[2] or 1) == 0 or Fraction(self.fps) <= 0):
            raise ValueError("Invalid frame rate")
        return self


class TrackSelectionSnapshot(TrackConstraints):
    """Server-owned choice for a single part. Account keys are opaque identifiers."""

    schema_version: Literal[1]
    bvid: RequestKey
    cid: int = Field(gt=0)
    account_key: RequestKey
    strict: bool = True
    confirmed_fallbacks: tuple[TrackConstraints, ...] = Field(default=(), strict=False)
    allow_transcode: bool = False
    observed_range: DynamicRange | None = None
    resume_fingerprint: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")

    @model_validator(mode="after")
    def check_fallbacks(self):
        for fallback in self.confirmed_fallbacks:
            if any(
                (getattr(self, key) is None) != (getattr(fallback, key) is None)
                for key in TrackConstraints.model_fields
            ):
                raise ValueError("Confirmed alternatives must specify the same dimensions")
        return self
