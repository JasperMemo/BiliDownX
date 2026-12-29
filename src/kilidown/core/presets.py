"""Local-only preset editing and deterministic submission snapshots."""

import os
import uuid

from pydantic import TypeAdapter

from kilidown.core.spawner import FileLock
from kilidown.core.template import home, render, root_for, within
from kilidown.domain import Media, require
from kilidown.schemas import PRESETS, Overrides, Preset, PresetConfig, Request

_catalog = TypeAdapter(dict[Preset, PresetConfig])


def _read():
    path = within(home(), home() / "presets.json")
    if not path.exists():
        return {}
    require(
        path.is_file() and path.stat().st_size <= 1024**2, "INVALID_INPUT", "Invalid local preset file"
    )
    entries = _catalog.validate_json(path.read_bytes())
    require(not entries.keys() & PRESETS.keys(), "CONFLICT", "Built-in presets cannot be overridden")
    return entries


def _effective(cfg):
    base = cfg.base
    opts = cfg.format
    assets = cfg.assets.effective()
    if base == "audio_podcast":
        codec = opts.audio_codec or "aac"
        policy = "copy" if codec == "aac" else "transcode"
        require(
            opts.audio_policy in (None, policy),
            "INVALID_INPUT",
            "MP3/FLAC require transcode. AAC uses copy.",
        )
        audio = {"audio_codec": codec, "audio_policy": policy}
    else:
        require(
            not opts.audio_codec and not opts.audio_policy,
            "INVALID_INPUT",
            "Use audio_podcast for audio conversion",
        )
        audio = {}
    require(
        base != "ai_transcript" or assets["subtitles"] == "srt",
        "INVALID_INPUT",
        "Transcript requires a subtitle",
    )
    return {**cfg.model_dump(exclude={"assets", "format"}), "assets": assets, "format": audio}


def _merge(cfg, changes):
    snapshot = cfg.model_dump()
    overrides = changes.model_dump(
        exclude_unset=True, exclude_none=True, include=set(Overrides.model_fields)
    )
    for k, v in overrides.items():
        if k in ("assets", "format"):
            if k == "format" and "audio_codec" in v:
                snapshot[k].pop("audio_policy", None)
            snapshot[k].update(v)
        else:
            snapshot[k] = v
    return PresetConfig.model_validate(snapshot)


def get_preset(name):
    if name in PRESETS:
        return PresetConfig(base=name)
    config = _read().get(name)
    require(config, "NOT_FOUND", "Unknown preset")
    return config


def describe(name, cfg):
    result = {"preset_id": name, "is_builtin": name in PRESETS, **PRESETS[cfg.base], **_effective(cfg)}
    if result["format"].get("audio_policy") == "transcode":
        result["container"] = result["format"]["audio_codec"]
    return result


def presets():
    entries = {name: PresetConfig(base=name) for name in PRESETS} | _read()
    return {
        "default_preset_id": "archive_1080p",
        "presets": [describe(name, cfg) for name, cfg in entries.items()],
    }


def _validate_target(cfg, name):
    root = root_for(cfg.root_id)
    sample = Media("BV1xx411c7mD", 1, 1, "Example", "Uploader", "2026-01-01", 1)
    render(root, cfg.naming_template, sample, name, base=cfg.base)
    return root


def save_preset(name, base, changes, op="save"):
    TypeAdapter(Preset).validate_python(name)
    require(name not in PRESETS, "CONFLICT", "Built-in presets are read-only")
    with FileLock("presets.lock"):
        entries = _read()
        require(op != "create" or name not in entries, "ALREADY_EXISTS")
        require(op != "update" or name in entries, "NOT_FOUND")
        if base is not None:
            cfg = PresetConfig(base=base)
        else:
            cfg = entries.get(name, PresetConfig())
        cfg = _merge(cfg, changes)
        _validate_target(cfg, name)
        result = describe(name, cfg)
        entries[name] = cfg
        blob = _catalog.dump_json(entries, indent=2)
        require(len(blob) <= 1024**2, "INVALID_INPUT", "Too many presets")
        tmp = within(home(), home() / (uuid.uuid4().hex + ".tmp"))
        try:
            with tmp.open("xb") as file:
                file.write(blob)
                file.flush()
                os.fsync(file.fileno())
            os.replace(tmp, within(home(), home() / "presets.json"))
        finally:
            tmp.unlink(missing_ok=True)
        return result


def snapshot(request: Request):
    cfg = _merge(get_preset(request.preset), request)
    root = _validate_target(cfg, request.preset)
    return {
        **_effective(cfg),
        "preset": request.preset,
        "inputs": request.inputs,
        "profile": dict(PRESETS[cfg.base]),
        "root": str(root),
    }
