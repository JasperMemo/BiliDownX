from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from kilidown.domain import normalize, require

Preset = Literal["archive_1080p", "archive_4k", "audio_podcast", "ai_transcript"]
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
    cover: bool = True
    subtitles: bool = True
    danmaku: bool = False
    metadata_json: bool = True
    nfo: bool = True


class Request(DTO):
    inputs: list[str] = Field(min_length=1, max_length=10)
    preset: Preset = "archive_1080p"
    engine: Engine = "yutto"
    root_id: str = Field(default="default", pattern=r"^[\w-]{1,48}$")
    naming_template: str = Field(default=DEFAULT_TEMPLATE, min_length=1, max_length=180)
    assets: Assets = Field(default_factory=Assets)
    idempotency_key: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_.:-]{1,128}$")

    def checked(self):
        self.inputs = [normalize(v) for v in self.inputs]
        require(self.preset != "ai_transcript" or self.assets.subtitles)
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
