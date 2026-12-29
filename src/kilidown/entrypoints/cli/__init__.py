"""Local script interface. Machine modes never emit human diagnostics on stdout."""

import argparse
import json
import sqlite3
import sys
import time

from pydantic import ValidationError

from kilidown.adapters.auth import login, secure_logs
from kilidown.core.client import Client, doctor
from kilidown.core.presets import describe, get_preset, presets, save_preset
from kilidown.domain import EXIT, TERMINAL, Failure, require
from kilidown.schemas import PRESETS, Overrides, Request, Result


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise Failure("INVALID_INPUT", "Invalid arguments. See --help.")


def parse(args):
    p = Parser(
        prog="kilidown",
        description="Local Bilibili archiver. Append --json for machine output, or --jsonl for a watch stream.",
    )
    top = p.add_subparsers(dest="cmd", required=True)
    top.add_parser("doctor")
    for name, subcommands in {
        "auth": "status login logout",
        "jobs": "list status watch pause resume cancel retry",
        "batch": "submit validate",
        "library": "list show verify",
        "presets": "list show render-path save create update",
        "worker": "run",
        "mcp": "serve",
        "web": "serve",
    }.items():
        group = top.add_parser(name).add_subparsers(dest="op", required=True)
        for op in subcommands.split():
            sub = group.add_parser(op)
            if name == "web":
                sub.add_argument("--host", choices=["127.0.0.1"], default="127.0.0.1")
                sub.add_argument("--port", type=int, default=8765)
            if name == "auth":
                if op == "login":
                    sub.add_argument("--qr", required=True, action="store_true")
                if op == "status":
                    sub.add_argument("--verify", action="store_true")
            if name == "batch":
                sub.add_argument("inputs", nargs="*")
                sub.add_argument("--stdin", action="store_true")
                sub.add_argument("--manifest", metavar="FILE")
                sub.add_argument(
                    "--expand",
                    choices=[
                        "auto",
                        "single",
                        "parts",
                        "ugc_season",
                        "season",
                        "series",
                        "favorite",
                        "up",
                        "toview",
                    ],
                )
                sub.add_argument("--parts", help="One-based range, e.g. 1,3-8 or all")
                sub.add_argument("--since-pubdate", metavar="YYYY-MM-DD")
                sub.add_argument("--keyword-filter")
                sub.add_argument("--max-items", type=int)
                options(sub)
                sub.set_defaults(preset=None)
            if name == "jobs":
                if op == "status":
                    sub.add_argument("job_id", nargs="?")
                    sub.add_argument("--idempotency-key")
                    sub.add_argument("--limit", type=int, default=100)
                    sub.add_argument("--cursor", type=int, default=0)
                    sub.add_argument(
                        "--detail", choices=["summary", "items", "assets"], default="summary"
                    )
                elif op != "list":
                    sub.add_argument("job_id")
            if name == "library":
                if op == "show":
                    sub.add_argument("ref")
                if op == "verify":
                    sub.add_argument("ref", nargs="?")
                    sub.add_argument(
                        "--incremental",
                        action="store_true",
                        help="Reuse successful checks on unchanged files for up to 24 hours",
                    )
                    sub.add_argument(
                        "--deep", action="store_true", help="Also read media packets with FFprobe"
                    )
                if op == "list":
                    for field in ["query", "uploader", "bvid", "archive-id", "root-id", "asset-kind"]:
                        sub.add_argument("--" + field)
                    sub.add_argument("--limit", type=int, default=20)
                    sub.add_argument("--cursor", type=int, default=0)
            if name == "presets" and op != "list":
                sub.add_argument("preset")
                if op in ("save", "create", "update"):
                    sub.add_argument(
                        "--base",
                        choices=PRESETS,
                        help="Select the built-in base and reset prior settings",
                    )
                    config_options(sub)
                if op == "render-path":
                    sub.add_argument("input")
                    sub.add_argument("--root-id")
                    sub.add_argument("--naming-template")
            if name == "worker":
                sub.add_argument("--idle-exit-sec", type=int, default=30)
    inspect = top.add_parser("inspect")
    inspect.add_argument("input")
    inspect.add_argument("--no-formats", action="store_true")
    get = top.add_parser("get")
    get.add_argument("input")
    options(get)
    return p.parse_args(args)


def config_options(p):
    p.add_argument("--engine", choices=["yutto", "yt_dlp", "yt-dlp"])
    p.add_argument("--root-id")
    p.add_argument("--naming-template")
    p.add_argument(
        "--danmaku", "--danmaku-format", nargs="?", const="xml", choices=["none", "xml", "ass", "both"]
    )
    cover = p.add_mutually_exclusive_group()
    cover.add_argument("--cover", "--cover-format", choices=["jpg", "webp", "none"])
    cover.add_argument("--no-cover", dest="cover", action="store_const", const="none")
    for kind in ("subtitles", "metadata-json", "nfo"):
        p.add_argument("--" + kind, action=argparse.BooleanOptionalAction)
    p.add_argument("--audio-format", "--audio-codec", choices=["aac", "m4a", "mp3", "flac"])
    p.add_argument("--audio-policy", choices=["copy", "transcode"])


def overrides(a):
    assets = {
        k: getattr(a, k)
        for k in ("cover", "subtitles", "metadata_json", "nfo", "danmaku")
        if getattr(a, k) is not None
    }
    return Overrides(
        engine=a.engine.replace("-", "_") if a.engine else None,
        root_id=a.root_id,
        naming_template=a.naming_template,
        assets=assets,
        format={
            "audio_codec": "aac" if a.audio_format == "m4a" else a.audio_format,
            "audio_policy": a.audio_policy,
        },
    )


def options(p):
    p.add_argument("--preset", default="archive_1080p")
    config_options(p)
    p.add_argument("--idempotency-key")
    p.add_argument("--dry-run", action="store_true")
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--watch", action="store_true")
    mode.add_argument("--wait", type=int, default=0, metavar="SECONDS")


def emit(obj):
    print(json.dumps(obj, ensure_ascii=False, allow_nan=False, separators=(",", ":")), flush=True)


def watch(client, job_id, deadline, stream, announce=False):
    from kilidown.core.spawner import FileLock

    last = None
    started = time.monotonic()
    if announce and not stream and "--json" not in sys.argv:
        print("job_id=" + job_id, file=sys.stderr, flush=True)
    while True:
        j = client.status(job_id, detail="assets")
        if j["status"] in TERMINAL or j["status"] == "paused":
            return j
        if time.monotonic() - started > 3:
            check = FileLock("worker.lock")
            if check.acquire():
                check.release()
                latest = client.status(job_id, detail="assets")
                if latest["status"] in TERMINAL:
                    return latest
                return {**latest, "worker_state": "needs_resume"}
        if stream and j != last:
            emit(
                {
                    "schema_version": "1.0",
                    "event": "job.snapshot",
                    "data": Result.from_payload(j).model_dump(mode="json", exclude_unset=True),
                }
            )
            last = j
        if deadline is not None and time.monotonic() >= deadline:
            return {**j, "wait_expired": True}
        time.sleep(0.5)


def dispatch(a, stream, start):
    cmd = a.cmd
    op = getattr(a, "op", None)
    if cmd == "doctor":
        return doctor()
    if cmd == "web":
        from kilidown.entrypoints.web import serve

        serve(a.host, a.port)
        return None
    if cmd == "mcp":
        from kilidown.entrypoints.mcp import serve

        serve()
        return None
    if cmd == "worker":
        from kilidown.core.worker import Worker

        require(0 <= a.idle_exit_sec <= 3600)
        return {"started": Worker().run(a.idle_exit_sec)}
    if cmd == "presets" and op != "render-path":
        if op == "list":
            return presets()
        if op == "show":
            return describe(a.preset, get_preset(a.preset))
        return save_preset(a.preset, a.base, overrides(a), op)
    if cmd == "batch":
        from kilidown.core.batch import Manifest, Selection, load_manifest, plan, source, summary

        require(sum(map(bool, (a.inputs, a.stdin, a.manifest))) == 1)
        require(0 <= a.wait <= 120)
        values = list(a.inputs)
        if a.stdin:
            for line in sys.stdin:
                if line.strip() and not line.strip().startswith("#"):
                    values.append(line.strip())
                    require(len(values) <= 500)
        structured = bool(
            a.manifest
            or a.expand
            or a.parts is not None
            or a.since_pubdate
            or a.keyword_filter
            or a.max_items is not None
            or any(source(v)["kind"] != "single" for v in values)
        )
        if structured or op == "validate":
            require(structured or len(values) <= 10)
            manifest = load_manifest(a.manifest) if a.manifest else Manifest(items=values)
            selector = overrides(a).model_dump(exclude_unset=True, exclude_none=True)
            selector.update(
                {
                    k: getattr(a, k)
                    for k in ("preset", "expand", "parts", "since_pubdate", "keyword_filter")
                    if getattr(a, k) is not None
                }
            )
            selection = Selection.model_validate(selector)
            if op == "validate" or a.dry_run:
                require(not (a.watch or a.wait or stream))
                return summary(
                    plan(manifest, selection, a.max_items),
                    "validated" if op == "validate" else "dry_run",
                )
            client = Client()
            j = client.batch(manifest, selection, a.max_items, a.idempotency_key)
            if not (a.wait or a.watch or stream) or j["worker_state"] == "needs_resume":
                return j
            return watch(client, j["job_id"], start + a.wait if a.wait else None, stream, True)
        a.inputs = values
        a.preset = a.preset or "archive_1080p"
    client = Client()
    if cmd == "presets":
        from kilidown.core.template import render, root_for

        cfg = get_preset(a.preset)
        m = client.remote().resolve(a.input)
        template = a.naming_template or cfg.naming_template
        return {
            "path": str(
                render(root_for(a.root_id or cfg.root_id), template, m, a.preset, base=cfg.base)
            ),
            "estimated": any(key in template for key in ("{quality}", "{codec}")),
        }
    if cmd == "auth":
        if op == "status":
            return client.auth_status(a.verify)
        if op == "logout":
            client.vault.logout()
            return client.vault.status()
        from kilidown.adapters.bilibili import Bili

        return login(client.vault, Bili(client.store))
    if cmd == "inspect":
        return client.inspect(a.input, not a.no_formats)
    if cmd in ("get", "batch"):
        require(0 <= a.wait <= 120)
        values = [a.input] if cmd == "get" else a.inputs
        request = Request(
            inputs=values,
            preset=a.preset,
            idempotency_key=a.idempotency_key,
            **overrides(a).model_dump(exclude_unset=True, exclude_none=True),
        )
        j = client.request(request, a.dry_run)
        if a.dry_run or not (a.wait or a.watch or stream) or j["worker_state"] == "needs_resume":
            return j
        return watch(client, j["job_id"], start + a.wait if a.wait else None, stream, True)
    if cmd == "jobs":
        if op == "list":
            return client.status(recent=True)
        if op == "status":
            return client.status(
                a.job_id, a.idempotency_key, detail=a.detail, limit=a.limit, cursor=a.cursor
            )
        if op == "watch":
            return watch(client, a.job_id, None, stream)
        return client.control(a.job_id, "retry_failed" if op == "retry" else op)
    if cmd == "library":
        if op == "show":
            return client.summary(a.ref)
        if op == "list":
            return client.library(
                a.query, a.uploader, a.bvid, a.asset_kind, a.archive_id, a.root_id, a.limit, a.cursor
            )
        return client.verify(a.ref, deep=a.deep, incremental=a.incremental)
    raise Failure("INVALID_INPUT")


def main():
    secure_logs()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf8")
    args = sys.argv[1:]
    start = time.monotonic()
    machine = "--json" in args or "--jsonl" in args
    stream = "--jsonl" in args
    command = "kilidown"
    error = None
    data = None
    stdio = args[:2] == ["mcp", "serve"]
    try:
        require(not (stream and "--json" in args))
        require(not (stdio and machine))
        a = parse([v for v in args if v not in ("--json", "--jsonl")])
        command = " ".join(filter(None, [a.cmd, getattr(a, "op", None)]))
        require(not stream or command in ("get", "batch submit", "jobs watch"))
        data = dispatch(a, stream, start)
        if stdio or a.cmd == "web":
            return
        if command in (
            "inspect",
            "get",
            "batch submit",
            "jobs list",
            "jobs status",
            "jobs watch",
            "jobs pause",
            "jobs resume",
            "jobs cancel",
            "jobs retry",
            "library list",
            "auth status",
            "presets list",
        ):
            data = Result.from_payload(data).model_dump(mode="json", exclude_unset=True)
        if command in ("jobs watch", "get", "batch submit") and data.get("status") in (
            "partial_failed",
            "failed",
            "cancelled",
        ):
            if data["status"] == "failed" and data.get("errors"):
                detail = data["errors"][0]
                error = Failure(detail["code"], detail["message"], detail["retry_after_sec"])
            elif data["status"] == "cancelled":
                error = Failure("CANCELLED")
            else:
                error = Failure("PARTIAL_FAILED")
        if data.get("worker_state") == "needs_resume":
            error = Failure(
                "WORKER_START",
                "Job saved. Run kilidown worker run or jobs resume with the saved job ID.",
            )
        if command == "library verify" and not data["valid"]:
            error = Failure("VERIFY")
    except Failure as exc:
        error = exc
    except ValueError, ValidationError:
        error = Failure("INVALID_INPUT")
    except sqlite3.OperationalError:
        error = Failure("STORAGE_BUSY")
    except KeyboardInterrupt:
        error = Failure("CANCELLED", "Observation interrupted")
    except Exception as exc:  # noqa: BLE001 - redact implementation exceptions at the CLI boundary
        error = Failure("INTERNAL", type(exc).__name__)
    code = EXIT.get(error.code, 1) if error else 0
    if stdio:
        if error:
            print(error.code, file=sys.stderr)
    elif machine:
        env = {
            "schema_version": "1.0",
            "ok": error is None,
            "command": command,
            "data": data,
            "error": error.data() if error else None,
            "meta": {"duration_ms": round((time.monotonic() - start) * 1000)},
        }
        if stream:
            env["event"] = "job." + str((data or {}).get("status", "error"))
        emit(env)
    else:
        print(
            json.dumps(
                data if not error else {"error": error.data(), "data": data},
                ensure_ascii=False,
                indent=2,
            ),
            file=sys.stderr if error else sys.stdout,
        )
    if code:
        raise SystemExit(code)
