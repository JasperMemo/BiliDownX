"""Plain domain values. No framework dependencies."""

import hashlib
import json
import re
from dataclasses import dataclass
from enum import StrEnum
from typing import Literal
from urllib.parse import parse_qs, urlsplit


class State(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    PAUSED = "paused"
    RETRY = "retry_wait"
    COMPLETED = "completed"
    PARTIAL = "partial_failed"
    FAILED = "failed"
    CANCELLED = "cancelled"


TERMINAL = {State.COMPLETED, State.FAILED, State.PARTIAL, State.CANCELLED}


def aggregate_state(states: set[str], desired: str) -> State:
    """Pause stops claims at item boundaries. Existing commits finish first."""
    if State.RUNNING in states:
        return State.RUNNING
    if State.PAUSED in states or (desired == "pause" and states & {State.QUEUED, State.RETRY}):
        return State.PAUSED
    for state in (State.QUEUED, State.RETRY, State.CANCELLED):
        if state in states:
            return state
    if State.FAILED in states:
        return State.FAILED if len(states) == 1 else State.PARTIAL
    return State.COMPLETED


EXIT = {
    "INVALID_INPUT": 2,
    "NOT_FOUND": 10,
    "ALREADY_EXISTS": 11,
    "CONFLICT": 12,
    "AUTH_REQUIRED": 20,
    "AUTH_EXPIRED": 21,
    "VIP_REQUIRED": 22,
    "VAULT": 23,
    "RATE_LIMITED_412": 30,
    "RISK_CONTROL_352": 31,
    "WBI_SIGN_FAILED": 32,
    "NETWORK_TIMEOUT": 40,
    "REGION_BLOCKED": 41,
    "ENGINE_MISSING": 50,
    "FFMPEG_MISSING": 51,
    "ENGINE_FAILED": 52,
    "QUALITY_UNAVAILABLE": 53,
    "ASSET_UNAVAILABLE": 54,
    "VERIFY": 55,
    "DISK_FULL": 60,
    "PATH_INVALID": 61,
    "STORAGE_BUSY": 62,
    "SQLITE_UNSAFE": 63,
    "WORKER_START": 64,
    "PARTIAL_FAILED": 65,
    "CANCELLED": 130,
    "INTERNAL": 1,
}


class Failure(Exception):
    def __init__(self, code: str, message: str = "", retry_after_sec: int = 0):
        self.code = code.removeprefix("ERR_")
        self.message = message or self.code
        self.retry_after_sec = retry_after_sec
        super().__init__(self.message)

    def data(self):
        return {
            "code": "ERR_" + self.code,
            "message": self.message,
            "retryable": self.code in {"STORAGE_BUSY", "NETWORK_TIMEOUT", "WORKER_START"}
            or self.retry_after_sec > 0,
            "retry_after_sec": self.retry_after_sec,
        }


def require(value, code="INVALID_INPUT", message=""):
    if not value:
        raise Failure(code, message)


def digest(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def normalize(value: str) -> str:
    value = value.strip()
    require(len(value) <= 2048 and not re.search(r"[\x00-\x20\\]", value))
    try:
        u = urlsplit(value)
    except ValueError:
        raise Failure("INVALID_INPUT") from None
    if u.scheme or u.netloc:
        require(
            u.scheme == "https"
            and u.netloc.lower() in {"www.bilibili.com", "m.bilibili.com", "bilibili.com", "b23.tv"}
        )
        if u.netloc.lower() == "b23.tv":
            require(re.fullmatch(r"/[A-Za-z0-9_-]{1,64}/?", u.path))
            return "https://b23.tv" + u.path.rstrip("/")
        require(u.path.startswith("/video/"))
        ref = u.path[7:].removesuffix("/")
    else:
        ref = u.path
    require(re.fullmatch(r"(?i:BV)1[0-9A-Za-z]{9}|(?i:AV)[1-9]\d{0,17}", ref))
    p = parse_qs(u.query, keep_blank_values=True).get("p")
    if p is not None:
        require(len(p) == 1 and re.fullmatch("[1-9][0-9]{0,4}", p[0]))
    return ref[:2].upper() + ref[2:] + ("?p=" + p[0] if p else "")


@dataclass(frozen=True)
class Media:
    bvid: str
    cid: int
    p_index: int
    title: str
    uploader: str
    pubdate: str
    duration_sec: int
    cover: str = ""
    uploader_mid: str = ""
    p_title: str = ""
    collection: str = ""
    category: str = ""

    @property
    def url(self):
        return f"https://www.bilibili.com/video/{self.bvid}?p={self.p_index}"


@dataclass(frozen=True)
class Capabilities:
    output: Literal["raw_tracks", "muxed_media", "assets_only"]
    resume: bool
    progress: str
