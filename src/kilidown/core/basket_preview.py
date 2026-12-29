"""Explicit, read-only basket resolution. Only the resolver may contact Bilibili."""

import json
from collections import Counter
from dataclasses import replace
from pathlib import Path
from typing import Literal

from kilidown.core.asset_state import Verification, plan_assets
from kilidown.core.basket import Basket, BasketItem, Text
from kilidown.core.batch import MAX_FILE
from kilidown.core.presets import snapshot
from kilidown.core.targets import Target, group_targets
from kilidown.core.worker import requested_formats
from kilidown.domain import Failure, digest, normalize, require
from kilidown.schemas import DTO, Request


class Unresolved(DTO, frozen=True):
    selection: BasketItem
    code: str


class PreviewTarget(DTO, frozen=True):
    ref: str
    cid: int
    collection: Text
    selections: tuple[BasketItem, ...]
    directory: str
    archive_id: str
    action: Literal["download", "skip", "repair", "confirm"]
    options_json: str
    assets_json: str

    @property
    def options(self):
        return json.loads(self.options_json)

    @property
    def asset_plan(self):
        return json.loads(self.assets_json)


class BasketPreview(DTO, frozen=True):
    basket_revision: int
    account_generation: str
    input_digest: str
    targets: tuple[PreviewTarget, ...]
    unresolved: tuple[Unresolved, ...]

    @property
    def counts(self):
        return dict(Counter(target.action for target in self.targets))

    @property
    def plan_digest(self):
        return digest(self.model_dump(mode="json"))

    def check_current(self, client, basket: Basket, plan_digest: str):
        """Recheck local inputs against a trusted preview without re-resolving media."""
        require(self.plan_digest == plan_digest, "CONFLICT", "预览摘要不匹配")
        self._check_inputs(client, basket)

    def _check_inputs(self, client, basket):
        require(
            self.basket_revision == basket.revision
            and self.account_generation == client.vault.session()["generation"]
            and self.input_digest == _configuration(basket)[1],
            "CONFLICT",
            "暂存篮、账号或配置已变化，请重新预览",
        )


def _configuration(basket):
    draft = basket.model_dump(mode="json", exclude={"previous"})
    require(
        len(json.dumps(draft, ensure_ascii=False).encode()) <= MAX_FILE,
        "INVALID_INPUT",
        "清单超过 2 MiB，请分篮",
    )
    configs = {}
    options = []
    for item in basket.selections:
        policy = basket.defaults.with_overrides(item.overrides)
        if policy not in configs:
            request = Request(inputs=[item.ref], **policy.model_dump(exclude_none=True))
            spec = snapshot(request)
            spec.pop("inputs")
            configs[policy] = spec
        options.append(configs[policy])
    return options, digest([draft, options])


def _resolve(client, basket, options, unresolved):
    if not basket.selections:
        return
    remote = client.remote()
    cache = {}
    for item, spec in zip(basket.selections, options, strict=True):
        ref = normalize(f"{item.ref}?p={item.p}")
        if ref not in cache:
            try:
                cache[ref] = remote.resolve(ref)
            except Failure as exc:
                if exc.retry_after_sec or exc.code == "AUTH_EXPIRED":
                    raise
                cache[ref] = exc.code
        media = cache[ref]
        if isinstance(media, str):
            unresolved.append(Unresolved(selection=item, code=media))
        elif media.p_index != item.p or item.cid not in (None, media.cid):
            unresolved.append(Unresolved(selection=item, code="CONFLICT"))
        else:
            collection = item.source.title or media.collection
            yield item, replace(media, collection=collection), spec


def _assets(target, registered, verification):
    spec = target.options
    profile = spec["profile"]
    wanted = requested_formats(spec["assets"])
    if profile["mode"] == "video":
        wanted.add(("video", profile["container"]))
    elif profile["mode"] == "audio_only":
        codec = spec["format"]["audio_codec"]
        wanted.add(("audio", profile["container"] if codec == "aac" else codec))

    expected = []
    primary_id = None
    for kind, fmt in sorted(wanted):
        row = {"kind": kind, "format": fmt}
        if kind == "cover":
            row["source_available"] = bool(target.media.cover)
        elif kind in ("metadata_json", "nfo"):
            row["source_available"] = True
        elif kind == "subtitle":
            # No language request during preview. Use only recorded track identities.
            tracks = [r for r in registered if r["kind"] == kind and r["format"] == fmt]
            if tracks:
                expected.extend(dict(row, lang=r["lang"]) for r in tracks)
                if profile["mode"] == "assets_only" and len(tracks) == 1:
                    primary_id = tracks[0]["asset_id"]
                continue
        expected.append(row)
    return plan_assets(
        target.archive_id,
        registered,
        expected=expected,
        root_reachable=Path(spec["root"]).is_dir(),
        verification=verification,
        primary_asset_id=primary_id,
    )


def _project(store, target: Target, verification):
    registered = store.rows(
        "SELECT asset_id, archive_id, kind, lang, format FROM downloaded_assets "
        "WHERE archive_id=? ORDER BY kind, lang, format",
        (target.archive_id,),
    )
    plan = _assets(target, registered, verification)
    requested = [item for item in plan["items"] if item["expected"]]
    if not registered:
        action = "download"
    elif all(item["reason"] == "VERIFIED" for item in requested):
        action = "skip"
    elif all(item["reason"] == "VERIFIED" or item["can_repair"] for item in requested):
        action = "repair"
    else:
        action = "confirm"
    media = target.media
    return PreviewTarget(
        ref=normalize(f"{media.bvid}?p={media.p_index}"),
        cid=media.cid,
        collection=media.collection,
        selections=tuple(target.selections),
        directory=str(target.directory),
        archive_id=target.archive_id,
        action=action,
        options_json=json.dumps(target.options, sort_keys=True),
        assets_json=json.dumps(plan, sort_keys=True),
    )


def preview_basket(client, basket: Basket, *, verification: Verification | None = None) -> BasketPreview:
    generation = client.vault.session()["generation"]
    options, input_digest = _configuration(basket)
    unresolved = []
    groups = group_targets(client.store, _resolve(client, basket, options, unresolved))
    preview = BasketPreview(
        basket_revision=basket.revision,
        account_generation=generation,
        input_digest=input_digest,
        targets=tuple(_project(client.store, target, verification) for target in groups),
        unresolved=tuple(unresolved),
    )
    preview._check_inputs(client, basket)
    return preview
