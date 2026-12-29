"""The same application operations back both CLI and MCP."""

import json
import os
import shutil
import sqlite3
import subprocess
import sys
import threading
import time
from importlib.metadata import version
from pathlib import Path

from kilidown.adapters.auth import Vault, identity
from kilidown.core.asset_state import Verification, plan_assets
from kilidown.core.spawner import ensure_worker, managed
from kilidown.domain import TERMINAL, Failure, normalize, require
from kilidown.ports.processes import launch_options, windows
from kilidown.schemas import Request


def vault_description():
    return "DPAPI + 受保护 DACL（当前用户）" if windows() else "非同步 Keychain（当前用户）"


def _disk_free(root: Path):
    # A new archive may not exist yet. Query its closest existing ancestor.
    while True:
        try:
            return shutil.disk_usage(root).free
        except FileNotFoundError:
            if root == root.parent:
                raise
            root = root.parent


def _worker_errors():
    if windows():
        import pywintypes

        return OSError, Failure, pywintypes.error
    return OSError, Failure


def doctor():
    vault = vault_description()
    from mcp.server.mcpserver import Context, MCPServer

    from kilidown.adapters.downloaders import binary
    from kilidown.adapters.storage.sqlite_store import Store, safe_sqlite
    from kilidown.core.template import home, local_environment, root_for

    require(safe_sqlite(), "SQLITE_UNSAFE", sqlite3.sqlite_version)
    store = Store()
    binaries = {}
    for name in ("ffmpeg", "ffprobe", "yutto", "yt-dlp"):
        args = [binary(name), "-version" if name.startswith("ff") else "--version"]
        if name == "yutto":
            # Do not pick up a user configuration in a health check.
            args = [
                sys.executable,
                "-B",
                "-I",
                "-c",
                "import yutto._core; from importlib.metadata import version; print(version('yutto'))",
            ]
        if name == "yt-dlp":
            args.insert(1, "--ignore-config")
        try:
            output = subprocess.run(
                args,
                cwd=home(),
                env={**os.environ, **local_environment()},
                stdin=subprocess.DEVNULL,
                capture_output=True,
                timeout=15,
                check=True,
                **launch_options(),
            )
        except OSError, subprocess.SubprocessError:
            raise Failure("ENGINE_MISSING", name) from None
        binaries[name] = {
            "path": binary(name),
            "version": output.stdout.decode("utf-8", "replace").splitlines()[0],
        }
    Vault()
    root = root_for()
    return {
        "python": sys.version.split()[0],
        "interpreter": sys.executable,
        "sqlite": sqlite3.sqlite_version,
        "sqlite_source_id": store.one("SELECT sqlite_source_id() id")["id"],
        "wal": store.one("PRAGMA journal_mode")["journal_mode"],
        "mcp": version("mcp"),
        "sdk": [MCPServer.__name__, Context.__name__],
        "pydantic": version("pydantic"),
        "tools": binaries,
        "root": str(root),
        "home": str(home()),
        "disk_free_bytes": _disk_free(root),
        "vault": vault,
        "network": "direct",
        "in_host_job": managed(),
        "time_utc": time.time(),
    }


def asset_view(record):
    a = dict(record)
    a["probe"] = json.loads(a["probe"])
    a["resource_uri"] = f"kilidown://archives/{a['archive_id']}/summary"
    if a["kind"] == "subtitle":
        a["resource_uri"] = f"kilidown://assets/{a['asset_id']}/transcript"
    return a


class _ScanStore:
    """Keep the exact ledger snapshot read by verify_library, even during publication."""

    def __init__(self, store):
        self.store = store
        self.tx = store.tx
        self.assets = []

    def rows(self, sql, args=()):
        rows = self.store.rows(sql, args)
        if "FROM downloaded_assets" in sql:
            self.assets = rows
        return rows


def _archive_state(group, verification=None):
    from kilidown.core.template import root_for

    first = group[0]
    try:
        reachable = root_for(first["root_id"]).is_dir()
    except OSError, Failure:
        reachable = False
    media = [a for a in group if a["kind"] in ("video", "audio", "subtitle")]
    transcript = len(media) == 1 and media[0]["kind"] == "subtitle"
    plan = plan_assets(
        first["archive_id"],
        group,
        root_reachable=reachable,
        verification=verification,
        primary_asset_id=media[0]["asset_id"] if transcript else None,
    )
    return {
        "archive_id": first["archive_id"],
        "has_manifest": plan["has_manifest"],
        "primary_verified": plan["primary_verified"],
        "checked_at": verification.checked_at if verification else None,
        "assets": [
            {k: item[k] for k in ("asset_id", "kind", "primary", "state", "diagnostic", "checked_at")}
            | {"created": row["created"]}
            for item, row in zip(plan["items"], group, strict=True)
        ],
    }


def _path_preview(spec):
    return {key: spec[key] for key in ("preset", "base", "root_id", "root", "naming_template")}


class Client:
    def __init__(self, store=None, vault=None):
        if store is None:
            from kilidown.adapters.storage.sqlite_store import Store

            store = Store()
        self.store = store
        self.vault = vault or Vault()
        self.lock = threading.Lock()
        self._remote = None
        self._generation = None

    def remote(self):
        from kilidown.adapters.bilibili import Bili

        with self.lock:
            session = self.vault.session()
            if session["generation"] != self._generation:
                self._remote = Bili(self.store, session["cookies"])
                self._generation = session["generation"]
            return self._remote

    def auth_status(self, verify_remote=False):
        from kilidown.core.template import root_for

        auth = self.vault.status()
        if verify_remote:
            s = identity(self.remote().nav())
            auth.update(
                username_masked=s["masked"],
                vip_status=s["vip_status"],
                last_verified_at=s["verified"],
                authenticated=True,
            )
        risk = self.store.risk()
        return {
            **auth,
            "rate_limit_state": "circuit_open" if risk["hits"] else "normal",
            "cooldown_until": risk["cooldown_until"],
            "engines": {e: version(e) for e in ("yutto", "yt-dlp")},
            "disk_free_bytes": _disk_free(root_for()),
            "wbi_ready": bool(
                self.store.one("SELECT 1 FROM cache WHERE name='wbi' AND expiry>?", (time.time(),))
            ),
        }

    def inspect(self, value, include_formats=True, *, include_pages=False):
        from kilidown.adapters.postprocess import metadata
        from kilidown.core.presets import snapshot
        from kilidown.core.template import render

        client = self.remote()
        if include_pages:
            info, page = client.video_info(normalize(value))
            m = client.media_from_info(info, page or 1)
        else:
            m = client.resolve(normalize(value))
        result = {
            **metadata(m),
            "source_kind": "video",
            "canonical_url": m.url,
            "already_archived": bool(
                self.store.one("SELECT 1 FROM downloaded_assets WHERE bvid=? AND cid=?", (m.bvid, m.cid))
            ),
        }
        try:
            spec = snapshot(Request(inputs=[m.url]))
            result["path_preview"] = _path_preview(spec)
            if m.title and m.uploader and m.pubdate:
                directory = render(
                    Path(spec["root"]), spec["naming_template"], m, spec["preset"], base=spec["base"]
                )
                result["path_preview"]["sample_directory"] = str(directory)
        except Failure, OSError:
            # Local output constraints must not prevent inspecting the remote media.
            pass
        if include_pages:
            result["cover"] = m.cover
            result["inspected_part"] = {
                "page": m.p_index,
                "cid": m.cid,
                "title": m.p_title,
                "explicit": bool(page),
            }
            result["pages"] = [
                {"part": p.get("part", ""), "duration": p.get("duration")} for p in info["pages"]
            ]
        if include_formats:
            formats = client.formats(m).copy()
            tracks = formats.pop("tracks")
            result.update(
                formats, available_codecs=sorted({t["codecs"] for t in tracks if t.get("codecs")})
            )
            if include_pages:
                # Only expose descriptive fields from the existing response, never stream URLs.
                fields = (
                    "type",
                    "id",
                    "codecs",
                    "width",
                    "height",
                    "bandwidth",
                    "frame_rate",
                    "dynamic_range",
                    "size_bytes",
                    "average_total_bitrate",
                )
                result["tracks"] = [
                    {key: track[key] for key in fields if track.get(key)}
                    for track in tracks
                    if track.get("type") in ("video", "audio")
                ]
            try:
                result["available_subtitle_langs"] = [s["lan"] for s in client.languages(m)]
            except Failure as e:
                if e.retry_after_sec:
                    raise
                result["subtitle_error"] = e.data()
        return result

    def request(self, request: Request, dry_run=False):
        from kilidown.core.presets import snapshot

        request.checked()
        spec = snapshot(request)
        if dry_run:
            return {
                "status": "dry_run",
                "accepted_inputs": len(request.inputs),
                "resolution_complete": False,
                "inputs": request.inputs,
                "preset": request.preset,
                "root_id": spec["root_id"],
                "naming_template": spec["naming_template"],
                "effective": {key: spec[key] for key in ("assets", "format", "engine", "base")},
                "preview": "Unresolved until inspection",
                "path_preview": _path_preview(spec),
            }
        job = self.store.submit(spec, request.idempotency_key, self.vault.session()["generation"])
        return self.receipt(job)

    def batch(self, manifest, overrides=None, limit=None, key=None, dry_run=False):
        from pydantic import TypeAdapter

        from kilidown.core.batch import plan, summary
        from kilidown.schemas import RequestKey

        spec = plan(manifest, overrides, limit)
        TypeAdapter(RequestKey | None).validate_python(key)
        if dry_run:
            result = summary(spec, "dry_run")
            paths = []
            for item in spec["batch"]:
                path = _path_preview(item["options"])
                if path not in paths:
                    paths.append(path)
            if len(paths) == 1:
                result["path_preview"] = paths[0]
            else:
                result["path_previews"] = paths
            return result
        job = self.store.submit(spec, key, self.vault.session()["generation"])
        return self.receipt(job)

    def receipt(self, job):
        state = "idle"
        if job["status"] not in TERMINAL | {"paused"}:
            try:
                state = ensure_worker()
            except _worker_errors():
                state = "needs_resume"
        return {
            k: job[k] for k in ("job_id", "status", "idempotency_key", "accepted_inputs", "counts")
        } | {
            "job_resource_uri": "kilidown://jobs/" + job["job_id"],
            "worker_state": state,
            "background_guarantee": "best_effort" if managed() else "detached",
            "poll_after_sec": 1,
            "wait_expired": False,
        }

    def control(self, job_id, action):
        job = self.store.control(job_id, action, self.vault.session()["generation"])
        return self.receipt(job) | {"desired_state": job["desired_state"], "action": action}

    def status(
        self, job_id=None, idempotency_key=None, recent=False, detail="summary", limit=100, cursor=0
    ):
        require(sum(map(bool, (job_id, idempotency_key, recent))) == 1)
        if recent:
            return {"status": "ok", "jobs": self.store.recent()}
        require(detail in ("summary", "items", "assets"))
        require(1 <= limit <= 100 and cursor >= 0)
        j = self.store.status(
            job_id, idempotency_key, with_assets=detail == "assets", offset=cursor, limit=limit
        )
        j["resolution_complete"] = all(
            i["media"] or i["status"] in ("failed", "cancelled") for i in j["items"]
        )
        j["total"] = len(j["items"])
        j["errors"] = [i["error"] for i in j["items"] if i["error"]][:20]
        j["warnings"] = [w for i in j["items"] for w in i["warnings"]][:20]
        j["dedup_hit"] = bool(j["counts"].get("skipped"))

        def fraction(i):
            if i["status"] in ("completed", "failed", "cancelled", "skipped"):
                return 1
            if i["stage"] in ("assets", "verifying", "staging", "validated", "publishing"):
                return 0.98
            if i["stage"] == "downloading" and i["estimated_bytes"]:
                return min(0.97, i["downloaded_bytes"] / i["estimated_bytes"])
            return 0

        j["progress_percent"] = round(100 * sum(map(fraction, j["items"])) / len(j["items"]), 2)
        j["downloaded_bytes"] = sum(i["downloaded_bytes"] or 0 for i in j["items"])
        r = self.store.risk()
        j["rate_limit_state"] = "circuit_open" if r["hits"] else "normal"
        j["cooldown_until"] = r["cooldown_until"]
        if detail == "summary":
            j.pop("items")
        else:
            j["next_cursor"] = cursor + limit if cursor + limit < j["total"] else None
            j["items"] = j["items"][cursor : cursor + limit]
            for item in j["items"]:
                if detail == "assets":
                    item["assets"] = [asset_view(a) for a in item.get("assets", []) if authorized(a)]
                else:
                    item.pop("assets", None)
            if detail == "assets" and j["total"] == 1 and len(j["items"]) == 1:
                j["assets"] = j["items"][0]["assets"]
        return j

    def verify(self, ref=None, *, deep=False, incremental=False):
        from kilidown.core.integrity import verify_library

        scan = _ScanStore(self.store)
        report = verify_library(scan, ref, deep=deep, incremental=incremental)
        verification = Verification(report, frozenset(a["asset_id"] for a in scan.assets), time.time())
        groups = {}
        for asset in scan.assets:
            groups.setdefault(asset["archive_id"], []).append(asset)
        return report | {
            "checked_at": verification.checked_at,
            "entries": [_archive_state(group, verification) for group in groups.values()],
        }

    def library(
        self,
        query=None,
        uploader=None,
        bvid=None,
        asset_kind=None,
        archive_id=None,
        root_id=None,
        limit=20,
        offset=0,
    ):
        require(1 <= limit <= 100 and offset >= 0)
        conditions = ["1=1"]
        params = []
        for name, value in (
            ("uploader", uploader),
            ("bvid", bvid),
            ("kind", asset_kind),
            ("archive_id", archive_id),
            ("root_id", root_id),
        ):
            if value:
                conditions.append(name + "=?")
                params.append(value)
        if query:
            conditions.append("(instr(title,?)>0 OR instr(uploader,?)>0)")
            params.extend([query, query])
        selection = " FROM downloaded_assets WHERE " + " AND ".join(conditions)
        total = self.store.one("SELECT count(DISTINCT archive_id) n" + selection, params)["n"]
        rows = self.store.rows(
            "SELECT archive_id,max(created) latest"
            + selection
            + " GROUP BY archive_id ORDER BY latest DESC,archive_id LIMIT ? OFFSET ?",
            (*params, limit, offset),
        )
        entries = []
        for r in rows:
            group = [
                asset_view(a)
                for a in self.store.rows(
                    "SELECT * FROM downloaded_assets WHERE archive_id=? ORDER BY kind",
                    (r["archive_id"],),
                )
                if authorized(a)
            ]
            if group:
                state = _archive_state(group)
                for asset, observation in zip(group, state["assets"], strict=True):
                    asset.update(observation)
                entries.append(
                    {
                        k: group[0][k]
                        for k in ("bvid", "cid", "archive_id", "title", "uploader", "preset", "root_id")
                    }
                    | state
                    | {
                        "assets": group,
                        "summary_uri": "kilidown://archives/" + r["archive_id"] + "/summary",
                        "transcript_uri": next(
                            (a["resource_uri"] for a in group if a["kind"] == "subtitle"), None
                        ),
                    }
                )
        return {
            "total": total,
            "entries": entries,
            "next_cursor": offset + limit if offset + limit < total else None,
        }

    def summary(self, ref):
        result = self.library(bvid=ref) if ref.startswith("BV") else self.library(archive_id=ref)
        require(result["entries"], "NOT_FOUND")
        require(len(result["entries"]) == 1, "CONFLICT", "Use archive_id")
        return result["entries"][0]

    def transcript(self, ref):
        from kilidown.adapters.postprocess import transcript

        name = "bvid" if ref.startswith("BV") else "asset_id"
        candidates = self.store.rows(
            "SELECT * FROM downloaded_assets WHERE kind='subtitle' AND " + name + "=?", (ref,)
        )
        require(candidates, "NOT_FOUND")
        require(len(candidates) == 1, "CONFLICT", "Use asset_id")
        return transcript(candidates[0])


def authorized(asset):
    from kilidown.core.template import root_for, within

    try:
        return bool(within(root_for(asset["root_id"]), Path(asset["abs_path"])))
    except OSError, Failure:
        return False
