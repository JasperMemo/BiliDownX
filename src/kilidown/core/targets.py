"""Resolve physical targets with the same archive identity as Worker.execute."""

from dataclasses import dataclass, field
from pathlib import Path

from kilidown.core.basket import BasketItem
from kilidown.core.worker import destination
from kilidown.domain import Media, digest, require


def _work_key(media, options):
    base = options["base"]
    template = options["naming_template"]
    identity = [media.bvid, media.cid, base, options["profile"], options["root"], template]
    if "{collection}" in template and media.collection:
        identity.append(media.collection)
    if "{preset}" in template and options["preset"] != base:
        identity.append(options["preset"])
    if "{codec}" in template and base == "audio_podcast":
        identity.append(options["format"]["audio_codec"])
    return digest(identity)


@dataclass
class Target:
    media: Media
    archive_id: str
    directory: Path
    options: dict
    selections: list[BasketItem] = field(default_factory=list)


def _union(left, right):
    merged = left.copy()
    for key, value in right.items():
        if value == left[key] or value in (False, "none"):
            continue
        if key == "danmaku" and left[key] != "none":
            merged[key] = "both"
        else:
            require(left[key] in (False, "none"), "CONFLICT", "同一路径的资产格式冲突")
            merged[key] = value
    return merged


def group_targets(store, resolved):
    # Path equality is case-insensitive on Windows. Render before grouping, including
    # cleaned/truncated collection names and any existing archive's recorded probe.
    targets: dict[Path, Target] = {}
    for item, media, options in resolved:
        archive_id, directory, _ = destination(
            store, Path(options["root"]), media, options, options["base"], _work_key(media, options)
        )
        target = targets.get(directory)
        if target is None:
            target = Target(media, archive_id, directory, options.copy())
            targets[directory] = target
        else:
            require(
                (media.bvid, media.cid, media.p_index)
                == (target.media.bvid, target.media.cid, target.media.p_index)
                and all(target.options[k] == v for k, v in options.items() if k != "assets"),
                "CONFLICT",
                "同一输出路径的身份或下载策略冲突",
            )
            target.options["assets"] = _union(target.options["assets"], options["assets"])
        target.selections.append(item)
    return tuple(targets.values())
