"""Loopback-only UI and JSON API over the shared application client."""

import asyncio
import json
import re
import secrets
import sqlite3
import threading
from pathlib import Path

import segno
from pydantic import ValidationError
from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException
from starlette.middleware import Middleware
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import FileResponse, JSONResponse, StreamingResponse
from starlette.routing import Route

from kilidown.adapters.auth import QRLogin
from kilidown.adapters.bilibili import Bili
from kilidown.core.batch import MAX_FILE, Manifest
from kilidown.core.client import Client
from kilidown.core.presets import describe, get_preset, presets, save_preset
from kilidown.core.template import configured_roots, within, workspace
from kilidown.domain import TERMINAL, Failure, require
from kilidown.schemas import DTO, Builtin, Overrides, Preset, Request, RequestKey

HOST = "127.0.0.1"


class Inspect(DTO):
    input: str
    include_formats: bool = True


class Verification(DTO):
    ref: str | None = None
    deep: bool = False
    incremental: bool = False


class Batch(DTO):
    manifest: Manifest
    idempotency_key: RequestKey | None = None


class SavePreset(Overrides):
    preset_id: Preset
    base: Builtin | None = None


class Poll(DTO):
    session_id: str


class Login:
    """Keep a single pending challenge per server. The upstream key stays in memory."""

    def __init__(self, client):
        self.client = client
        self.lock = threading.Lock()
        self.session = None

    def start(self):
        with self.lock:
            self.session = QRLogin(self.client.vault, Bili(self.client.store))
            self.session_id = secrets.token_urlsafe(24)
            return {
                "session_id": self.session_id,
                "qr_data_url": segno.make(self.session.url).png_data_uri(scale=6),
                "expires_in": 180,
            }

    def poll(self, body):
        with self.lock:
            require(self.session and body.session_id == self.session_id, "AUTH_EXPIRED")
            result = self.session.poll()
            if result["status"] == "authenticated":
                self.session = None
            return result

    def logout(self):
        with self.lock:
            self.session = None
            self.client.vault.logout()
            return self.client.vault.status()


def error(exc, status):
    return JSONResponse({"ok": False, "error": exc.data()}, status_code=status)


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


def api(path, operation, model=None, *, query=False):
    """Validate JSON before running blocking SDK operations off the event loop."""

    async def endpoint(request):
        args = []
        if model:
            raw = bytearray()
            async for chunk in request.stream():
                if len(raw) + len(chunk) > MAX_FILE:
                    raise HTTPException(413)
                raw.extend(chunk)
            args.append(model.model_validate_json(raw or b"{}"))
        elif query:
            args.append(request.query_params)
        else:
            require(not request.query_params)
        data = await run_in_threadpool(operation, *args, **request.path_params)
        return JSONResponse({"ok": True, "data": data})

    return Route("/api/" + path, endpoint, methods=["POST" if model else "GET"])


def create_app(client=None, root=None):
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

    def health():
        return {
            "status": "ok",
            "sqlite_source_id": client.store.one("SELECT sqlite_source_id() id")["id"],
        }

    def library(query=None):
        params = dict(query or {})
        require(
            params.keys()
            <= {"query", "uploader", "bvid", "asset_kind", "archive_id", "root_id", "limit", "cursor"}
        )
        return client.library(
            limit=int(params.pop("limit", 20)), offset=int(params.pop("cursor", 0)), **params
        )

    def job(query=None, *, job_id):
        params = dict(query or {})
        require(params.keys() <= {"limit", "cursor", "detail"})
        return client.status(
            job_id,
            detail=params.get("detail", "items"),
            cursor=int(params.get("cursor", 0)),
            limit=int(params.get("limit", 100)),
        )

    async def events(request):
        job_id = request.path_params["job_id"]
        first = await run_in_threadpool(client.status, job_id)

        async def stream():
            snapshot = first
            while True:
                payload = json.dumps({"ok": True, "data": snapshot}, ensure_ascii=False)
                yield f"event: job.snapshot\ndata: {payload}\n\n"
                if snapshot["status"] in TERMINAL or await request.is_disconnected():
                    return
                await asyncio.sleep(1)
                snapshot = await run_in_threadpool(client.status, job_id)

        return StreamingResponse(
            stream(), media_type="text/event-stream", headers={"X-Accel-Buffering": "no"}
        )

    def batch(body, *, validate):
        return client.batch(body.manifest, key=body.idempotency_key, dry_run=validate)

    def save(body):
        changes = Overrides.model_validate(
            body.model_dump(exclude={"preset_id", "base"}, exclude_unset=True)
        )
        return save_preset(body.preset_id, body.base, changes)

    def control(body, job_id, action):
        require(action in ("pause", "resume", "cancel"), "NOT_FOUND")
        return client.control(job_id, action)

    routes = [
        Route("/", static),
        Route("/static/{name:path}", static),
        Route("/assets/brand/{name:path}", static),
        api("bootstrap", lambda: {"token": token}),
        api("health", health),
        api("auth/status", client.auth_status),
        api("auth/qr/start", lambda body: login.start(), DTO),
        api("auth/qr/poll", login.poll, Poll),
        api("auth/logout", lambda body: login.logout(), DTO),
        api("inspect", lambda body: client.inspect(body.input, body.include_formats), Inspect),
        api("jobs", lambda: client.status(recent=True)),
        api("jobs", client.request, Request),
        api("jobs/{job_id}", job, query=True),
        Route("/api/jobs/{job_id}/events", events),
        api("jobs/{job_id}/{action}", control, DTO),
        api("batch/validate", lambda body: batch(body, validate=True), Batch),
        api("batch/submit", lambda body: batch(body, validate=False), Batch),
        api("presets", presets),
        api("presets", save, SavePreset),
        api("presets/{name}", lambda name: describe(name, get_preset(name))),
        api("library", library, query=True),
        api("library/verify", lambda body: client.verify(**body.model_dump()), Verification),
        api("library/{ref}", client.summary),
        api("settings", lambda: {"roots": configured_roots()}),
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
