"""Serial scheduling, parallel transfer within one selected engine. No daemon."""

import errno
import json
import sqlite3
import threading
import time
from dataclasses import replace
from pathlib import Path

from kilidown.adapters.auth import Vault, secure_logs
from kilidown.adapters.storage.sqlite_store import Store, uid
from kilidown.core.spawner import FileLock
from kilidown.core.template import render, root_for, within
from kilidown.domain import Failure, digest, require
from kilidown.schemas import PRESETS, Assets


def requested_formats(assets):
    wanted = set()
    for key, kind in (("cover", "cover"), ("subtitles", "subtitle"), ("danmaku", "danmaku")):
        fmt = assets[key]
        if fmt == "both":
            wanted.update({(kind, "xml"), (kind, "ass")})
        elif fmt != "none":
            wanted.add((kind, fmt))
    if assets["metadata_json"]:
        wanted.add(("metadata_json", "json"))
    if assets["nfo"]:
        wanted.add(("nfo", "nfo"))
    return wanted


def destination(store, root, media, spec, base, work_key):
    """Keep existing IDs stable and reuse equivalent templates targeting the same physical archive."""
    archive_id = digest(["archive", work_key])

    def path(probe):
        return render(root, spec["naming_template"], media, spec["preset"], base=base, probe=probe)

    rows = store.rows(
        "SELECT * FROM downloaded_assets WHERE bvid=? AND cid=? AND root_id=?",
        (media.bvid, media.cid, spec["root_id"]),
    )
    for a in rows:
        if a["archive_id"] == archive_id:
            return archive_id, within(root, Path(a["abs_path"]).parent), True
    default = path({})
    for a in rows:
        current = Path(a["abs_path"]).parent
        if current == path(json.loads(a["probe"])):
            return a["archive_id"], within(root, current), True
    return archive_id, default, False


class ExpansionPaused(Exception):
    """An uncommitted enumeration can be safely restarted on resume."""


class Worker:
    def __init__(self, store=None, vault=None):
        self.store = store or Store()
        self.vault = vault or Vault()
        self.owner = uid()
        self.client = None
        self.generation = None

    def session(self, auth):
        from kilidown.adapters.bilibili import Bili

        if self.generation != auth["generation"]:
            if self.client:
                self.client.http.close()
            self.client = Bili(self.store, auth["cookies"])
            self.generation = auth["generation"]
        return self.client

    def execute(self, t):
        from kilidown.adapters.downloaders import ENGINES, checkpoint, probe, space
        from kilidown.adapters.postprocess import Sidecars, commit, manifest, metadata, verified

        spec = t["spec"]
        if t["phase"] == "publishing" and spec.get("mode") != "repair":
            commit(self.store, t, json.loads(t["manifest"]))
            return
        stage_dir = None
        estimate = 0

        def tick(stage):
            progress = None
            if stage_dir and stage == "downloading":
                sizes = []
                for p in stage_dir.iterdir():
                    if p.name.startswith("media") and p.is_file():
                        try:
                            sizes.append((p.name, p.stat().st_size))
                        except FileNotFoundError:
                            continue
                partial = sum(
                    n for k, n in sizes if k.endswith((".m4s", ".part")) or k.startswith("media.f")
                )
                written = max(partial, max((n for _, n in sizes), default=0))
                progress = (written, estimate or None, spec["engine"])
            desired = self.store.tick(t, stage, progress=progress)
            if stage == "expanding" and desired == "pause":
                raise ExpansionPaused()
            require(
                t["generation"] == self.vault.session()["generation"], "AUTH_EXPIRED", "Account changed"
            )

        if spec.get("mode") == "repair":
            from kilidown.core.repair import execute_repair

            def repair_client():
                auth = self.vault.session()
                require(t["generation"] == auth["generation"], "AUTH_EXPIRED")
                return self.session(auth)

            if t["phase"] != "publishing":
                tick("verifying")
            execute_repair(self.store, t, repair_client, tick)
            return
        tick("resolving")
        auth = self.vault.session()
        require(t["generation"] == auth["generation"], "AUTH_EXPIRED")
        client = self.session(auth)
        if t["source"] == "@expand":
            from kilidown.adapters.bilibili.collections import expand

            self.store.expand(t, expand(client, spec, tick))
            return
        if "batch" in spec:
            leaf = json.loads(t["source"])
            spec = spec["batch"][leaf["index"]]["options"]
            media = client.resolve(leaf["ref"])
            require(
                not leaf.get("cid") or int(leaf["cid"]) == media.cid, "CONFLICT", "Part identity changed"
            )
            if leaf.get("collection"):
                media = replace(media, collection=leaf["collection"])
        else:
            media = client.resolve(t["source"])
        root = root_for(spec["root_id"])
        require(str(root) == spec["root"], "PATH_INVALID", "Authorized root changed")
        from kilidown.adapters.postprocess.formats import transcode_audio

        preset = spec.get("base", spec["preset"])
        profile = spec["profile"]
        require(profile == PRESETS[preset], "CONFLICT", "Preset changed since submission")
        template = spec["naming_template"]
        # Preserve P0 keys while separating aliases/encodings used in the physical path.
        identity = [media.bvid, media.cid, preset, profile, str(root), template]
        if "{collection}" in template and media.collection:
            identity.append(media.collection)
        if "{preset}" in template and spec["preset"] != preset:
            identity.append(spec["preset"])
        if "{codec}" in template and preset == "audio_podcast":
            identity.append(spec.get("format", {}).get("audio_codec", "aac"))
        work_key = digest(identity)
        archive_id, directory, known = destination(self.store, root, media, spec, preset, work_key)
        self.store.resolved(t, work_key, archive_id, metadata(media))
        assets = Assets.model_validate(spec["assets"]).effective()
        wanted = requested_formats(assets)
        main = {"video": "video", "audio_only": "audio", "assets_only": None}[profile["mode"]]
        codec = spec.get("format", {}).get("audio_codec", "aac")
        ext = profile["container"] if codec == "aac" else codec
        prior = self.store.rows("SELECT * FROM downloaded_assets WHERE archive_id=?", (archive_id,))
        existing = {(a["kind"], a["format"]): a for a in prior if verified(a)}
        missing = wanted - existing.keys()
        need_media = main and (main, ext) not in existing
        if not missing and not need_media:
            self.store.finish(t, "skipped")
            return
        dimensions = json.loads(existing.get(("video", ext), {}).get("probe", "{}"))
        work = within(root, root / ".kilidown-tmp" / work_key[:24])
        work.mkdir(parents=True, exist_ok=True)
        space(work)
        files = []
        local_audio = existing.get(("audio", "m4a")) if main == "audio" else None
        if need_media and not local_audio:
            require(
                not within(root, directory / ("media." + ext)).exists(),
                "ALREADY_EXISTS",
                "Target exists but is unknown or changed. Verify the library first.",
            )
            tick("probing")
            if preset == "archive_4k":
                require(auth["cookies"].get("SESSDATA"), "AUTH_REQUIRED")
            formats = client.formats(media)
            if preset == "archive_4k":
                require(
                    120 in formats["available_qualities"],
                    "QUALITY_UNAVAILABLE",
                    "No playable 4K (120) stream. Verify VIP and video availability.",
                )
            rates = [
                max(
                    (
                        f.get("bandwidth") or 0
                        for f in formats["tracks"]
                        if f["type"] == k and (k == "audio" or f["id"] <= profile["quality"])
                    ),
                    default=0,
                )
                for k in (["audio", "video"] if main == "video" else ["audio"])
            ]
            estimate = int(sum(rates) * media.duration_sec / 8)
            space(work, estimate)
            engine = spec["engine"]
            stage_dir = checkpoint(work, media, preset, engine, formats)
            tick("downloading")
            # An already-open circuit must also prevent new engine launches.
            if self.store.risk()["hits"]:
                client.nav()
            output = ENGINES[engine](self.vault, self.store).execute(
                media, stage_dir, preset, auth["cookies"], tick
            )
            tick("verifying")
        transient_audio = None
        if need_media:
            if local_audio:
                output = within(root, Path(local_audio["abs_path"]))
            if codec in ("mp3", "flac"):
                if not local_audio:
                    transient_audio = output
                output, dimensions = transcode_audio(
                    output, work, codec, media.duration_sec, self.store, tick
                )
            else:
                dimensions = probe(output, preset, media.duration_sec)
            if not known:
                directory = render(
                    root, spec["naming_template"], media, spec["preset"], base=preset, probe=dimensions
                )
            files.append((main, "", output, dimensions))
        sides, warnings = Sidecars(client, tick).produce(
            media, work, assets, missing, existing=existing, dimensions=dimensions
        )
        if need_media and codec == "flac":
            warnings.append(
                {
                    "kind": "audio",
                    "code": "SOURCE_LOSSY_AAC",
                    "message": "FLAC was transcoded from lossy AAC.",
                }
            )
        files.extend(sides)
        if preset == "ai_transcript" and ("subtitle", "srt") not in existing:
            require(any(k == "subtitle" for k, *_ in files), "ASSET_UNAVAILABLE", "No usable subtitles")
        if not files:
            require(existing, "ASSET_UNAVAILABLE")
            self.store.finish(t, "skipped", warnings=warnings)
            return
        tick("staging")
        plan = manifest(media, spec, archive_id, directory, files, warnings)
        self.store.publish(t, "staged", plan)
        for step in plan["entries"]:
            require(Path(step["source"]).stat().st_size == step["asset"]["bytes"], "VERIFY")
        self.store.publish(t, "validated", plan)
        tick("validated")
        self.store.publish(t, "publishing", plan)
        commit(self.store, t, plan)
        if transient_audio:
            # Publication is final. An occupied temporary file cannot invalidate the archive.
            try:
                within(work, transient_audio).unlink(missing_ok=True)
            except Failure, OSError:
                pass

    def process(self, t):
        stop = threading.Event()

        def renew():
            while not stop.wait(25):
                try:
                    self.store.tick(t, committing=True)
                except Failure, sqlite3.Error:
                    return

        th = threading.Thread(target=renew, daemon=True)
        th.start()
        try:
            self.execute(t)
            return
        except ExpansionPaused:
            self.store.finish(t, "retry_wait")
            return
        except Failure as e:
            error = e
        except OSError as e:
            error = Failure("DISK_FULL" if e.errno == errno.ENOSPC else "PATH_INVALID")
        except Exception as e:  # noqa: BLE001 - isolate an adapter failure without logging its payload
            error = Failure("INTERNAL", type(e).__name__)
        finally:
            stop.set()
            th.join(3)
        status = "cancelled" if error.code == "CANCELLED" else "failed"
        if error.retry_after_sec and self.store.risk()["hits"] < 3:
            status = "retry_wait"
        try:
            self.store.finish(t, status, error)
        except Failure as e:
            if e.code != "CONFLICT":
                raise
            # A sleep/resume gap can outlive the lease. The stale call has fully unwound.
            # Only the serial owner of worker.lock may reconcile it.
            self.store.recover()

    def run(self, idle=30):
        lock = FileLock("worker.lock")
        if not lock.acquire(timeout=0.2):
            return False
        try:
            self.vault.sweep()
            self.store.recover()
            last = time.monotonic()
            while True:
                if task := self.store.claim(self.owner):
                    self.process(task)
                    last = time.monotonic()
                    continue
                if self.store.pending():
                    last = time.monotonic()
                elif time.monotonic() - last >= idle:
                    with FileLock("lifecycle.lock"):
                        if not self.store.pending():
                            lock.release()
                            return True
                time.sleep(0.35)
        finally:
            lock.release()


if __name__ == "__main__":
    secure_logs()
    Worker().run()
