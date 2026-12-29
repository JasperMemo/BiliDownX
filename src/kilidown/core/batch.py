"""Offline structured intent validation. No API calls, job creation or output writes here."""

import json
import os
import re
from datetime import date
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import parse_qs, urlsplit

import win32con
import win32file
from pydantic import Field, StrictInt

from kilidown.core.presets import snapshot
from kilidown.core.template import within
from kilidown.domain import Failure, digest, normalize, require
from kilidown.schemas import DTO, Overrides, Preset, Request

MAX_INPUTS = 500
MAX_ITEMS = 1000
MAX_FILE = 2 * 1024 * 1024
Parts = (
    Annotated[str, Field(max_length=4096)]
    | Annotated[list[StrictInt], Field(min_length=1, max_length=MAX_ITEMS)]
)
Expand = Literal["auto", "single", "parts", "ugc_season", "season", "series", "favorite", "up", "toview"]


class Selection(Overrides):
    preset: Preset = "archive_1080p"
    expand: Expand = "auto"
    parts: Parts | None = None
    since_pubdate: date | None = None
    keyword_filter: str | None = Field(default=None, min_length=1, max_length=120)


class Entry(Selection):
    input: str = Field(min_length=1, max_length=2048)


class Manifest(DTO):
    defaults: Selection = Field(default_factory=Selection)
    items: list[Entry | str] = Field(min_length=1, max_length=MAX_INPUTS)
    max_items: int = Field(default=MAX_ITEMS, ge=1, le=MAX_ITEMS, strict=True)


def parse_parts(value):
    if value is None or value == "all":
        return None
    selected = set()
    for token in value if isinstance(value, list) else value.split(","):
        m = re.fullmatch(r"([1-9][0-9]{0,4})(?:-([1-9][0-9]{0,4}))?", str(token).strip())
        require(m, "INVALID_INPUT", "Expected a parts range such as 1,3-7")
        lo = int(m[1])
        hi = int(m[2] or m[1])
        require(lo <= hi and hi - lo < MAX_ITEMS, "INVALID_INPUT", "Invalid or oversized parts range")
        selected.update(range(lo, hi + 1))
        require(len(selected) <= MAX_ITEMS)
    return sorted(selected)


def source(value, expand="auto", parts=None):
    value = value.strip()
    require(0 < len(value) <= 2048 and not re.search(r"[\x00-\x20\\]", value))
    try:
        u = urlsplit(value)
    except ValueError:
        raise Failure("INVALID_INPUT") from None
    kind = None
    params = {}
    host = u.netloc.lower()
    path = u.path.rstrip("/")
    q = parse_qs(u.query, keep_blank_values=True)

    def number(key):
        vals = q.get(key, [])
        require(len(vals) == 1 and re.fullmatch(r"[1-9]\d{0,17}", vals[0]))
        return int(vals[0])

    if host == "space.bilibili.com" and u.scheme == "https":
        m = re.fullmatch(
            r"/([1-9]\d{0,17})(?:/(video|upload/video|favlist|lists/([1-9]\d{0,17})|channel/seriesdetail|channel/collectiondetail))?",
            path,
        )
        require(m)
        mid = int(m[1])
        if m[2] == "favlist":
            if q.get("ftype") == ["collect"]:
                kind, params = "season", {"mid": mid, "season_id": number("fid")}
            else:
                kind, params = "favorite", {"media_id": number("fid")}
        elif m[3]:
            require(q.get("type", ["season"]) in (["season"], ["series"]))
            kind = q.get("type", ["season"])[0]
            params = {"mid": mid, kind + "_id": int(m[3])}
        elif m[2] and m[2].startswith("channel/"):
            kind = "season" if "collection" in m[2] else "series"
            params = {"mid": mid, kind + "_id": number("sid")}
        else:
            kind, params = "up", {"mid": mid}
    elif (
        host == "www.bilibili.com"
        and u.scheme == "https"
        and path in ("/list/watchlater", "/watchlater")
    ):
        kind = "toview"
    elif (
        host == "www.bilibili.com"
        and u.scheme == "https"
        and (m := re.fullmatch(r"/list/([1-9]\d{0,17})", path))
    ):
        kind, params = "series", {"mid": int(m[1]), "series_id": number("sid")}
    if kind:
        require(
            expand in ("auto", kind) and parts is None, "INVALID_INPUT", "Unexpected collection selector"
        )
        return {"kind": kind, **params}
    ref = normalize(value)
    require(expand in ("auto", "single", "parts", "ugc_season"))
    if expand == "auto":
        expand = "parts" if parts is not None else "single"
    require(
        not ("?p=" in ref and expand != "single"), "INVALID_INPUT", "Use one explicit part or a range"
    )
    require(parts is None or expand == "parts")
    return {"kind": expand, "ref": ref, "parts": parse_parts(parts)}


def _unique(pairs):
    result = {}
    for k, v in pairs:
        require(
            isinstance(k, str) and k not in result, "INVALID_INPUT", "Duplicate or invalid manifest key"
        )
        result[k] = v
    return result


def yaml_document(text):
    import yaml

    class Restricted(yaml.SafeLoader):
        def compose_node(self, parent, index):
            if (
                self.check_event(yaml.AliasEvent)
                or getattr(self.peek_event(), "anchor", None) is not None
            ):
                raise Failure("INVALID_INPUT", "YAML anchors and aliases are not supported")
            self.depth = getattr(self, "depth", 0) + 1
            require(self.depth <= 12)
            node = super().compose_node(parent, index)
            self.depth -= 1
            return node

        def construct_mapping(self, node, deep=False):
            return _unique(self.construct_pairs(node, deep=True))

    try:
        return yaml.load(text, Loader=Restricted)
    except yaml.YAMLError, ValueError, OverflowError:
        raise Failure("INVALID_INPUT", "Invalid YAML manifest") from None


def load_manifest(path):
    file = Path(path).absolute()
    require(
        file.suffix.lower() in {".json", ".jsonl", ".yaml", ".yml"}
        and not file.drive.startswith("\\\\")
        and win32file.GetDriveType(file.anchor) == win32con.DRIVE_FIXED
        and all(":" not in p and not os.path.isreserved(p) for p in file.parts[1:]),
        "PATH_INVALID",
    )
    file = within(file.parent, file)
    require(file.is_file(), "NOT_FOUND", "Missing local manifest")
    with file.open("rb") as f:
        blob = f.read(MAX_FILE + 1)
    return parse_manifest(blob, file.suffix.lower()[1:])


def parse_manifest(blob, fmt):
    require(fmt in {"json", "jsonl", "yaml", "yml"})
    require(len(blob) <= MAX_FILE, "INVALID_INPUT", "Manifest exceeds 2 MiB")
    try:
        text = blob.decode("utf-8-sig")
        if fmt == "jsonl":
            obj = []
            for line in text.splitlines():
                if line.strip():
                    require(len(obj) < MAX_INPUTS)
                    obj.append(json.loads(line, object_pairs_hook=_unique))
        elif fmt == "json":
            obj = json.loads(text, object_pairs_hook=_unique)
        else:
            obj = yaml_document(text)
    except RecursionError, ValueError:
        raise Failure("INVALID_INPUT", "Invalid manifest encoding or structure") from None
    if isinstance(obj, list):
        obj = {"items": obj}
    require(isinstance(obj, dict))
    if "inputs" in obj:
        require("items" not in obj)
        obj["items"] = obj.pop("inputs")
    return Manifest.model_validate(obj)


def plan(manifest, overrides=None, limit=None):
    """CLI overrides win over per-item fields, then file defaults, then the local preset."""
    require(limit is None or 1 <= limit <= MAX_ITEMS)
    budget = min(manifest.max_items, limit if limit is not None else MAX_ITEMS)
    require(1 <= budget <= MAX_ITEMS and len(manifest.items) <= budget)
    items = []
    explicit = set()
    for item in manifest.items:
        if isinstance(item, str):
            item = Entry(input=item)
        fields = {}
        for models in (manifest.defaults, item, overrides):
            if not models:
                continue
            for key, val in models.model_dump(
                exclude_unset=True, exclude_none=True, mode="json"
            ).items():
                if key in ("assets", "format"):
                    fields.setdefault(key, {}).update(val)
                else:
                    fields[key] = val
        cfg = Entry.model_validate(fields)
        origin = source(cfg.input, cfg.expand, cfg.parts)
        params = cfg.model_dump(
            include=set(Overrides.model_fields), exclude_unset=True, exclude_none=True
        )
        spec = snapshot(Request(inputs=[cfg.input], preset=cfg.preset, **params))
        spec.pop("inputs")
        selector = {
            "origin": origin,
            "since": cfg.since_pubdate.isoformat() if cfg.since_pubdate else None,
            "keyword": cfg.keyword_filter,
            "options": spec,
        }
        token = digest(selector)
        require(token not in explicit, "CONFLICT", "Duplicate manifest request")
        explicit.add(token)
        items.append(selector)
    lower = sum(len(p["origin"].get("parts") or [1]) for p in items)
    require(lower <= budget, "INVALID_INPUT", "Parts exceed item budget")
    return {"inputs": ["@expand"], "batch": items, "max_items": budget}


def summary(spec, status):
    return {
        "status": status,
        "accepted_inputs": len(spec["batch"]),
        "max_items": spec["max_items"],
        "source_kinds": sorted({p["origin"]["kind"] for p in spec["batch"]}),
        "resolution_complete": False,
    }
