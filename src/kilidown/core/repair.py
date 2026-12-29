"""Trusted, single-archive sidecar tasks. Submit repair_plan's result via Store.submit."""

import json
import re
import time
from pathlib import Path
from uuid import uuid4

from kilidown.adapters.postprocess import Sidecars, commit, manifest, metadata
from kilidown.core.asset_state import Verification, plan_assets
from kilidown.core.integrity import verify_library
from kilidown.core.template import root_for, within
from kilidown.domain import Media, digest, require

_FORMATS = {"cover": {"jpg", "webp"}, "subtitle": {"srt"}, "danmaku": {"xml", "ass"}}


def _identity(row):
    return row["kind"], row.get("lang") or "", row["format"]


def _origin(store, primary):
    # The producing leaf, including aliases and batch overrides, owns the preset snapshot.
    row = store.one(
        """SELECT j.spec,i.source,w.media,w.work_key FROM job_items w
           JOIN job_inputs i USING(input_id) JOIN jobs j USING(job_id)
           JOIN publications p USING(input_id)
           WHERE w.archive_id=? AND p.phase='committed' AND EXISTS (
             SELECT 1 FROM json_each(p.manifest,'$.entries') e
             WHERE json_extract(e.value,'$.asset.asset_id')=?)
           ORDER BY j.created DESC LIMIT 1""",
        (primary["archive_id"], primary["asset_id"]),
    )
    require(row, "CONFLICT", "Missing original preset snapshot")
    spec = json.loads(row["spec"])
    if "batch" in spec:
        spec = spec["batch"][json.loads(row["source"])["index"]]["options"]
    preset = {k: v for k, v in spec.items() if k not in ("inputs", "sources")}
    media = Media(**json.loads(row["media"]))
    require(
        preset["preset"] == primary["preset"]
        and preset["root_id"] == primary["root_id"]
        and (media.bvid, media.cid) == (primary["bvid"], primary["cid"]),
        "CONFLICT",
        "Archive identity changed",
    )
    return preset, media, row["work_key"]


def _selection(archive_id, rows, expected):
    if expected is None:
        expected = [r for r in rows if r["kind"] in _FORMATS]
    selected = []
    seen = set()
    for item in expected:
        require(item.get("archive_id", archive_id) == archive_id, "CONFLICT")
        kind, lang, fmt = key = _identity(item)
        require(fmt in _FORMATS.get(kind, ()) and key not in seen)
        if kind == "subtitle":
            require(not lang or re.fullmatch(r"[a-zA-Z0-9_-]{1,24}", lang))
        else:
            require(not lang)
        seen.add(key)
        selected.append(
            {
                "kind": kind,
                "lang": lang,
                "format": fmt,
                "source_available": item.get("source_available", True),
            }
        )
    return selected


def _scan(store, archive_id, expected):
    rows = store.rows(
        "SELECT * FROM downloaded_assets WHERE archive_id=? ORDER BY asset_id", (archive_id,)
    )
    mains = [r for r in rows if r["kind"] in ("video", "audio")]
    require(len(mains) == 1, "CONFLICT", "Expected one registered primary")
    primary = mains[0]
    preset, media, work_key = _origin(store, primary)
    root = root_for(primary["root_id"])
    require(str(root) == preset["root"], "PATH_INVALID", "Authorized root changed")
    for row in rows:
        require(row["root_id"] == primary["root_id"], "PATH_INVALID")
        within(root, Path(row["abs_path"]))
    selected = _selection(archive_id, rows, expected)
    report = verify_library(store, archive_id)
    evidence = Verification(report, frozenset(r["asset_id"] for r in rows), time.time())
    state = plan_assets(
        archive_id, rows, expected=selected, root_reachable=root.is_dir(), verification=evidence
    )
    items = [i for i in state["items"] if i["expected"] or i["primary"]]
    for item in items:
        item.pop("checked_at")
    spec = {
        "mode": "repair",
        "inputs": [archive_id],
        "archive_id": archive_id,
        "preset_snapshot": preset,
        "primary_asset_id": primary["asset_id"],
        "primary_sha256": primary["sha256"],
        "selection": selected,
        "primary_verified": state["primary_verified"],
        "items": items,
    }
    spec["plan_digest"] = digest(spec)
    return spec, rows, primary, media, work_key, state


def repair_plan(store, archive_id, expected=None):
    """Default to registered sidecars. Explicit identities may include unregistered targets."""
    return _scan(store, archive_id, expected)[0]


class _TrackClient:
    """Keep Sidecars' preferred-language fallback within one confirmed language."""

    def __init__(self, client, lang):
        self.client = client
        self.lang = lang

    def languages(self, media):
        return [t for t in self.client.languages(media) if t.get("lan") == self.lang]

    def request(self, url):
        return self.client.request(url)


def _produce(client, tick, media, work, preset, items, existing, dimensions):
    files, warnings = [], []
    missing = set()
    for item in items:
        kind, lang, fmt = _identity(item)
        if item["reason"] == "SOURCE_UNAVAILABLE":
            warnings.append({"kind": kind, "format": fmt, "lang": lang, "code": "SOURCE_UNAVAILABLE"})
        if not item["can_repair"]:
            continue
        if kind != "subtitle":
            missing.add((kind, fmt))
            continue
        tracks, issues = Sidecars(_TrackClient(client, lang), tick).produce(
            media, work, preset["assets"], {(kind, fmt)}
        )
        files.extend(tracks)
        for issue in issues:
            if issue["code"] == "ERR_ASSET_UNAVAILABLE":
                issue["code"] = "SOURCE_UNAVAILABLE"
            warnings.append(dict(issue, lang=lang))
    if missing:
        if any(kind == "cover" for kind, _ in missing):
            refreshed = client.resolve(media.url)
            require(
                (refreshed.bvid, refreshed.cid) == (media.bvid, media.cid),
                "CONFLICT",
                "Part identity changed",
            )
            media = refreshed
        sides, issues = Sidecars(client, tick).produce(
            media, work, preset["assets"], missing, existing=existing, dimensions=dimensions
        )
        files.extend(sides)
        warnings.extend(issues)
    return files, warnings


def execute_repair(store, task, get_client, tick):
    """Execute under the serial worker lease, including interrupted publication replay."""
    frozen = task["spec"]
    archive_id = frozen["archive_id"]
    require(task["source"] == archive_id, "CONFLICT")
    current, rows, primary, media, work_key, state = _scan(store, archive_id, frozen["selection"])
    main = next(i for i in current["items"] if i["primary"])
    require(current["primary_verified"], "VERIFY", "Primary verification failed: " + main["state"])
    for key in ("primary_asset_id", "primary_sha256", "preset_snapshot"):
        require(current[key] == frozen[key], "CONFLICT", "Primary or preset changed")
    require(frozen["primary_verified"], "CONFLICT", "Unverified primary at confirmation")
    allowed = {_identity(i) for i in frozen["items"] if i["can_repair"]}
    preset = current["preset_snapshot"]
    root = root_for(primary["root_id"])
    directory = Path(primary["abs_path"]).parent
    registered = {_identity(r): r for r in rows}
    if task["phase"] == "publishing":
        publication = json.loads(task["manifest"])
    else:
        require(
            all(i["reason"] != "REVIEW_EXISTING" for i in current["items"]),
            "ALREADY_EXISTS",
            "Sidecar content changed",
        )
        require(current == frozen, "CONFLICT", "Repair plan changed. Verify again.")
        store.resolved(task, work_key, archive_id, metadata(media))
        existing = {
            (i["kind"], i["format"]): registered[_identity(i)]
            for i in state["items"]
            if i["state"] == "verified" and i["kind"] == "danmaku"
        }
        remote = any(i["action"] == "fetch_remote" for i in current["items"])
        work = within(root, root / ".kilidown-tmp" / uuid4().hex)
        if allowed:
            work.mkdir(parents=True)
        files, warnings = _produce(
            get_client() if remote else None,
            tick,
            media,
            work,
            preset,
            current["items"],
            existing,
            json.loads(primary["probe"]),
        )
        if not files:
            store.finish(task, "skipped", warnings=warnings)
            return
        tick("staging")
        publication = manifest(media, preset, archive_id, directory, files, warnings)
        for entry in publication["entries"]:
            asset = entry["asset"]
            if prior := registered.get(_identity(asset)):
                asset.update(abs_path=prior["abs_path"], asset_id=prior["asset_id"])
                require(not within(root, Path(asset["abs_path"])).exists(), "ALREADY_EXISTS")
    for entry in publication["entries"]:
        asset = entry["asset"]
        require(
            asset["archive_id"] == archive_id
            and asset["root_id"] == primary["root_id"]
            and _identity(asset) in allowed,
            "CONFLICT",
            "Outside repair selection",
        )
    if task["phase"] != "publishing":
        store.publish(task, "staged", publication)
        store.publish(task, "validated", publication)
        tick("validated")
        store.publish(task, "publishing", publication)
    commit(store, task, publication)
