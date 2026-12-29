"""Loopback-only UI and JSON API over the shared application client."""

import asyncio
import json
import re
import secrets
import sqlite3
import threading
import time
from functools import cache
from importlib.metadata import version
from pathlib import Path
from typing import Annotated, Literal

import segno
from pydantic import AliasChoices, Field, StrictBool, TypeAdapter, ValidationError
from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException
from starlette.middleware import Middleware
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import FileResponse, JSONResponse, StreamingResponse
from starlette.routing import Route

from kilidown.adapters.auth import QRLogin
from kilidown.adapters.downloaders import binary
from kilidown.core.client import Client, vault_description
from kilidown.core.spawner import FileLock
from kilidown.domain import TERMINAL, Failure, State, require
from kilidown.schemas import (
    DTO,
    Builtin,
    Engine,
    Overrides,
    Preset,
    Request,
    RequestKey,
    TrackConstraints,
)

HOST = "127.0.0.1"


class RetryCounts(DTO):
    failed: int = Field(ge=0, strict=True)
    cancelled: int = Field(ge=0, strict=True)


class Retry(DTO):
    expected: RetryCounts | None = None


class Inspect(DTO):
    input: str
    include_formats: bool = True


Digest = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]


class Single(DTO):
    input: str = Field(min_length=1, max_length=2048)


class Uploader(DTO):
    mid: int = Field(gt=0, lt=10**18)
    page: int | None = Field(None, ge=1, le=100)
    view_id: str | None = Field(None, pattern=r"^[0-9a-f]{32}$")
    keyword: str = Field("", max_length=2048)
    since: str | None = None
    until: str | None = None


class Revision(DTO):
    revision: int = Field(ge=0)


class BasketSubmit(Revision):
    plan_digest: Digest
    idempotency_key: RequestKey


class Candidates(DTO):
    asset_id: RequestKey
    candidates: list[str] = Field(min_length=1, max_length=100)


class Rebind(DTO):
    asset_id: RequestKey
    relative_path: str = Field(min_length=1, max_length=2048)


class Attachment(DTO):
    kind: Literal["cover", "subtitle", "danmaku"]
    format: Literal["jpg", "webp", "srt", "xml", "ass"]
    lang: str = Field("", pattern=r"^[a-zA-Z0-9_-]{0,24}$")


class Repair(DTO):
    archive_id: RequestKey
    expected: list[Attachment] | None = Field(None, min_length=1, max_length=100)
    plan_digest: Digest | None = None
    idempotency_key: RequestKey | None = None


class Tracks(DTO):
    bvid: str = Field(pattern=r"^BV1[0-9A-Za-z]{9}$")
    cid: int = Field(gt=0)
    constraints: TrackConstraints
    engine: Engine = "yt_dlp"


@cache
def _basket_edit():
    from kilidown.core.basket import BasketItem, Policy, SourceRef
    from kilidown.core.batch import MAX_ITEMS

    class Add(Revision):
        action: Literal["add"]
        items: list[BasketItem] = Field(min_length=1, max_length=MAX_ITEMS)

    class Remove(Revision):
        action: Literal["remove_source"]
        source: SourceRef
        item: BasketItem | None = None

    class Defaults(Revision):
        action: Literal["apply_defaults"]
        defaults: Policy

    class Undo(Revision):
        action: Literal["undo"]

    return Add | Remove | Defaults | Undo


class Verification(DTO):
    ref: str | None = None
    deep: bool = False
    incremental: bool = False


@cache
def _request_models():
    from kilidown.core.batch import MAX_ITEMS, Manifest, Selection

    class Batch(DTO):
        manifest: Manifest | None = None
        format: Literal["json", "jsonl", "yaml", "yml"] | None = None
        content: str | None = None
        idempotency_key: RequestKey | None = None

    class Job(Request, Selection):
        dry_run: StrictBool = False
        max_items: int | None = Field(default=None, ge=1, le=MAX_ITEMS, strict=True)
        audio_format: Literal["m4a", "mp3", "flac"] | None = None
        audio_policy: Literal["copy", "transcode"] | None = None

    return Batch, Job


def __getattr__(name):
    # Preserve module-level access without loading native storage at import time.
    if name == "Bili":
        from kilidown.adapters.bilibili import Bili

        return Bili
    if name == "MAX_FILE":
        from kilidown.core.batch import MAX_FILE

        return MAX_FILE
    if name in ("Batch", "Job"):
        batch, job = _request_models()
        return batch if name == "Batch" else job
    raise AttributeError(name)


class SavePreset(Overrides):
    preset_id: Preset = Field(validation_alias=AliasChoices("name", "preset_id"))
    base: Builtin | None = None


class Poll(DTO):
    session_id: str = Field(validation_alias=AliasChoices("qrcode_key", "session_id"))


class Login:
    """Keep a single pending challenge per server. The upstream key stays in memory."""

    def __init__(self, client):
        self.client = client
        self.lock = threading.Lock()
        self.session = None

    def start(self):
        from kilidown.adapters.bilibili import Bili

        with self.lock:
            self.session = QRLogin(self.client.vault, Bili(self.client.store))
            self.session_id = secrets.token_urlsafe(24)
            qr = segno.make(self.session.url)
            return {
                "session_id": self.session_id,
                "qrcode_key": self.session_id,
                "svg": qr.svg_inline(scale=6, light="white"),
                "qr_data_url": qr.png_data_uri(scale=6),
                "expires_in": 180,
            }

    def poll(self, body):
        with self.lock:
            require(self.session and body.session_id == self.session_id, "AUTH_EXPIRED")
            result = self.session.poll()
            if result["status"] == "authenticated":
                self.session = None
            messages = {
                "waiting": "等待扫码",
                "scanned": "已扫码，请确认登录",
                "authenticated": "已登录",
            }
            return {**result, "message": messages[result["status"]]}

    def logout(self):
        with self.lock:
            self.session = None
            self.client.vault.logout()
            return self.client.vault.status()


def _public_metadata(value):
    if isinstance(value, dict):
        return {key: _public_metadata(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_public_metadata(item) for item in value]
    if isinstance(value, str) and re.search(
        r"(?i)//|bearer\s+|(?:cookie|token|authorization|access_key|dedeuserid(?:__ckmd5)?|"
        r"password|sid|sessdata|bili_jct|buvid\d|qrcode_key|w_rid)\s*[:=]",
        value,
    ):
        return "[redacted]"
    return value


def error(exc, status):
    info = exc.data()
    info["message"] = _public_metadata(info["message"])
    if status == 429:
        info["next_retry"] = time.time() + exc.retry_after_sec
    return JSONResponse({"ok": False, "error": info}, status_code=status)


async def http_error(request, exc):
    code = {404: "NOT_FOUND", 405: "METHOD_NOT_ALLOWED", 413: "TOO_LARGE"}
    return error(Failure(code.get(exc.status_code, "INVALID_INPUT")), exc.status_code)


async def guard(request, call_next):
    headers = request.headers
    host = headers.get("host", "")
    if (
        not re.fullmatch(r"127\.0\.0\.1(?::[0-9]{1,5})?", host)
        or headers.get("origin") not in (None, "http://" + host)
        or headers.get("sec-fetch-site") in ("cross-site", "same-site")
    ):
        return error(Failure("FORBIDDEN"), 403)
    if request.method not in ("GET", "HEAD") and not secrets.compare_digest(
        headers.get("x-kilidown-token", "").encode(), request.app.state.token.encode()
    ):
        return error(Failure("CSRF"), 403)
    try:
        response = await call_next(request)
    except Failure as exc:
        status = {"NOT_FOUND": 404, "CONFLICT": 409, "ALREADY_EXISTS": 409}
        response = error(exc, 429 if exc.retry_after_sec else status.get(exc.code, 400))
    except ValidationError, ValueError:
        response = error(Failure("INVALID_INPUT"), 400)
    except sqlite3.OperationalError:
        response = error(Failure("STORAGE_BUSY"), 503)
    except Exception:  # noqa: BLE001 - redact unexpected failures at the HTTP boundary
        response = error(Failure("INTERNAL"), 500)
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    return response


def api(path, operation, model=None, *, query=False, method=None, strict=False):
    """Validate JSON before running blocking SDK operations off the event loop."""

    from kilidown.core.batch import MAX_FILE

    Batch, _ = _request_models()
    validator = TypeAdapter(model) if model and strict else None

    async def endpoint(request):
        args = []
        if model:
            if strict:
                require(not request.query_params)
            raw = bytearray()
            # A 2 MiB text manifest can expand to six bytes per character in JSON.
            maximum = 6 * MAX_FILE + 1024 if model is Batch else MAX_FILE
            async for chunk in request.stream():
                if len(raw) + len(chunk) > maximum:
                    raise HTTPException(413)
                raw.extend(chunk)
            if validator:
                body = validator.validate_json(raw, strict=True)
            else:
                body = model.model_validate_json(raw or b"{}")
            if model is Batch and body.content is None and len(raw) > MAX_FILE:
                raise HTTPException(413)
            args.append(body)
        elif query:
            args.append(request.query_params)
        else:
            require(not request.query_params)
        data = await run_in_threadpool(operation, *args, **request.path_params)
        return JSONResponse({"ok": True, "data": data})

    return Route("/api/" + path, endpoint, methods=[method or ("POST" if model else "GET")])


def create_app(client=None, root=None):
    from kilidown.core.batch import MAX_FILE, MAX_ITEMS, Manifest, Selection, parse_manifest, source
    from kilidown.core.presets import describe, get_preset, presets, save_preset
    from kilidown.core.template import configured_roots, home, within, workspace

    Batch, Job = _request_models()
    client = client or Client()
    root = root or workspace() or Path.cwd()
    token = secrets.token_urlsafe(32)
    login = Login(client)

    def static(request):
        base = root / ("assets/brand" if request.url.path.startswith("/assets/") else "web")
        name = request.path_params.get("name", "index.html")
        try:
            require(not any(c in name for c in "\\:\0"))
            path = within(base, base / name)
            require(path.is_file())
        except OSError, ValueError, Failure:
            raise HTTPException(404) from None
        return FileResponse(path)

    def bootstrap():
        return {
            "token": token,
            "csrf_token": token,
            "version": version("kilidown"),
            "home": str(home()),
            "default_root": configured_roots()["default"],
            "features": {"batch": True, "sse": True, "settings_write": False},
        }

    def settings():
        return {
            "home": str(home()),
            "roots": configured_roots(),
            "isolation": f"{vault_description()}，工作进程使用独立临时目录",
            "sqlite_version": sqlite3.sqlite_version,
            "engines": {name: version(name) for name in ("yutto", "yt-dlp")},
        }

    def health():
        try:
            binary("ffmpeg")
            available = True
        except Failure:
            available = False
        with FileLock("lifecycle.lock"):
            lock = FileLock("worker.lock")
            running = not lock.acquire()
            lock.release()
        return {
            "status": "ok",
            "worker_state": "running" if running else "idle",
            "ffmpeg_available": available,
            "sqlite_version": sqlite3.sqlite_version,
            "sqlite_source_id": client.store.one("SELECT sqlite_source_id() id")["id"],
        }

    def auth_status():
        data = client.auth_status()
        return {
            **data,
            "logged_in": data["authenticated"],
            "user": {"username_masked": data["username_masked"]} if data["authenticated"] else None,
            "expires_hint": None,
        }

    def library(query=None):
        params = dict(query or {})
        if "offset" in params:
            require("cursor" not in params or params["cursor"] == params["offset"])
            params["cursor"] = params.pop("offset")
        require(
            params.keys()
            <= {"query", "uploader", "bvid", "asset_kind", "archive_id", "root_id", "limit", "cursor"}
        )
        offset = int(params.pop("cursor", 0))
        require(0 <= offset < 2**63)
        return client.library(limit=int(params.pop("limit", 20)), offset=offset, **params)

    def jobs(query):
        require(set(query) <= {"status", "limit", "offset"})
        limit, offset = int(query.get("limit", 20)), int(query.get("offset", 0))
        require(1 <= limit <= 100 and 0 <= offset < 2**63)
        status = query.get("status")
        where = " WHERE status=?" if status else ""
        args = (State(status).value,) if status else ()
        total = client.store.one("SELECT count(*) n FROM jobs" + where, args)["n"]
        rows = client.store.rows(
            "SELECT job_id,idempotency_key,status,desired_state,created,"
            "json_extract(spec,'$.preset') AS preset FROM jobs"
            + where
            + " ORDER BY created DESC,job_id LIMIT ? OFFSET ?",
            (*args, limit, offset),
        )
        return {
            "status": "ok",
            "jobs": rows,
            "total": total,
            "next_cursor": offset + limit if offset + limit < total else None,
        }

    def submit(body):
        options = body.model_dump(include=set(Selection.model_fields), exclude_unset=True)
        if body.audio_format or body.audio_policy:
            require(not options.get("format"))
            codec = "aac" if body.audio_format == "m4a" else body.audio_format
            options["format"] = {"audio_codec": codec, "audio_policy": body.audio_policy}
        selectors = {"expand", "parts", "since_pubdate", "keyword_filter"}
        if (
            body.max_items is None
            and not selectors.intersection(options)
            and all(source(value)["kind"] == "single" for value in body.inputs)
        ):
            request = Request(inputs=body.inputs, idempotency_key=body.idempotency_key, **options)
            result = client.request(request, dry_run=body.dry_run)
            return {**result, "accepted_inputs": len(body.inputs)}
        manifest = Manifest(
            items=body.inputs, defaults=Selection(**options), max_items=body.max_items or MAX_ITEMS
        )
        return client.batch(manifest, key=body.idempotency_key, dry_run=body.dry_run)

    def job_snapshot(job_id, *, detail="summary", cursor=0, limit=100):
        data = client.status(job_id, detail=detail, cursor=cursor, limit=limit)
        if detail != "summary":
            return data
        # Aggregate over every input, including those beyond the SDK's item page.
        totals = client.store.one(
            """SELECT CASE WHEN min(coalesce(estimated_bytes, 0)) > 0
                           THEN sum(estimated_bytes) END AS estimated_bytes,
                      min(CASE WHEN status='retry_wait' AND next_retry>0
                               THEN next_retry END) AS next_retry
               FROM job_inputs LEFT JOIN transfer_progress USING(input_id)
               WHERE job_id=?""",
            (job_id,),
        )
        return data | totals

    def job(query=None, *, job_id):
        params = dict(query or {})
        require(params.keys() <= {"limit", "cursor", "detail"})
        data = job_snapshot(
            job_id,
            detail=params.get("detail", "items"),
            cursor=int(params.get("cursor", 0)),
            limit=int(params.get("limit", 100)),
        )
        for item in data.get("items", []):
            if item["media"]:
                item.update(title=item["media"]["title"], p_index=item["media"]["p_index"])
        return data

    async def events(request):
        job_id = request.path_params["job_id"]
        first = await run_in_threadpool(job_snapshot, job_id)

        async def stream():
            snapshot = first
            while True:
                payload = json.dumps({"ok": True, "data": snapshot}, ensure_ascii=False)
                yield f"event: job.snapshot\ndata: {payload}\n\n"
                if snapshot["status"] in TERMINAL:
                    yield "event: done\ndata: {}\n\n"
                    return
                if await request.is_disconnected():
                    return
                await asyncio.sleep(1)
                snapshot = await run_in_threadpool(job_snapshot, job_id)

        return StreamingResponse(
            stream(), media_type="text/event-stream", headers={"X-Accel-Buffering": "no"}
        )

    def batch(body, *, validate):
        manifest = body.manifest
        if manifest is None:
            require(body.content is not None and body.format)
            blob = body.content.encode()
            if len(blob) > MAX_FILE:
                raise HTTPException(413)
            manifest = parse_manifest(blob, body.format)
        else:
            require(body.content is None and body.format is None)
        return client.batch(manifest, key=body.idempotency_key, dry_run=validate)

    def save(body, name=None):
        require(name is None or name == body.preset_id)
        changes = Overrides.model_validate(
            body.model_dump(exclude={"preset_id", "base"}, exclude_unset=True)
        )
        return save_preset(body.preset_id, body.base, changes, op="update" if name else "create")

    retry_lock = threading.Lock()

    def retry_failed(body, job_id):
        # Serialize the summary check and SDK call across concurrent browser requests.
        with retry_lock:
            job = client.status(job_id)
            counts = job["counts"]
            affected = {state: counts.get(state, 0) for state in ("failed", "cancelled")}
            require(job["status"] in TERMINAL and any(affected.values()), "CONFLICT")
            if body.expected:
                require(body.expected.model_dump() == affected, "CONFLICT")
            client.check_cooldown()
            return client.control(job_id, "retry_failed") | {"affected": affected}

    def control(body, job_id, action):
        require(action in ("pause", "resume", "cancel"), "NOT_FOUND")
        return client.control(job_id, action)

    def explore(body):
        return _public_metadata(client.explore(**body.model_dump()))

    def preview(body):
        plan = client.preview_basket(body.revision)
        return _public_metadata(
            {
                "revision": plan.basket_revision,
                "plan_digest": plan.plan_digest,
                "counts": plan.counts,
                "unresolved": [item.model_dump(mode="json") for item in plan.unresolved],
                "targets": [
                    target.model_dump(mode="json", exclude={"options_json", "assets_json"})
                    | {"asset_plan": target.asset_plan}
                    for target in plan.targets
                ],
            }
        )

    routes = [
        Route("/", static),
        Route("/static/{name:path}", static),
        Route("/assets/brand/{name:path}", static),
        api("bootstrap", bootstrap),
        api("health", health),
        api("auth/status", auth_status),
        api("auth/qr/start", lambda body: login.start(), DTO),
        api("auth/qr/poll", login.poll, Poll),
        api("auth/logout", lambda body: login.logout(), DTO),
        api(
            "inspect",
            lambda body: client.inspect(body.input, body.include_formats, include_pages=True),
            Inspect,
        ),
        api("explore", explore, Single | Uploader, strict=True),
        api("basket", lambda: client.basket().model_dump(mode="json")),
        api(
            "basket/edit",
            lambda body: client.edit_basket(**dict(body)).model_dump(mode="json"),
            _basket_edit(),
            strict=True,
        ),
        api("basket/preview", preview, Revision, strict=True),
        api(
            "basket/submit",
            lambda body: client.submit_basket(**body.model_dump()),
            BasketSubmit,
            strict=True,
        ),
        api(
            "library/locate",
            lambda body: client.locate(**body.model_dump()),
            Candidates | Rebind,
            strict=True,
        ),
        api("library/repair", lambda body: client.repair(**body.model_dump()), Repair, strict=True),
        api("tracks/plan", lambda body: client.plan_tracks(**body.model_dump()), Tracks, strict=True),
        api("jobs", jobs, query=True),
        api("jobs", submit, Job),
        api("jobs/{job_id}", job, query=True),
        Route("/api/jobs/{job_id}/events", events),
        api("jobs/{job_id}/retry_failed", retry_failed, Retry),
        api("jobs/{job_id}/{action}", control, DTO),
        api("batch/validate", lambda body: batch(body, validate=True), Batch),
        api("batch/submit", lambda body: batch(body, validate=False), Batch),
        api("presets", presets),
        api("presets", save, SavePreset),
        api("presets/{name}", save, SavePreset, method="PUT"),
        api("presets/{name}", lambda name: describe(name, get_preset(name))),
        api("library", library, query=True),
        api("library/verify", lambda body: client.verify(**body.model_dump()), Verification),
        api("library/{ref}", client.summary),
        api("settings", settings),
    ]
    app = Starlette(
        routes=routes,
        middleware=[Middleware(BaseHTTPMiddleware, dispatch=guard)],
        exception_handlers={HTTPException: http_error},
    )
    app.state.token = token
    return app


def serve(host, port):
    require(host == HOST and 1 <= port <= 65535)
    import uvicorn

    app = create_app()
    print(f"http://{HOST}:{port}/", flush=True)
    uvicorn.run(app, host=HOST, port=port, proxy_headers=False, access_log=False)
