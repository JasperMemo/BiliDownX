"""Desktop-only transport boundary around the existing Web API."""

import re
import secrets

from starlette.datastructures import Headers
from starlette.responses import JSONResponse

from kilidown.entrypoints.web import create_app

_READ = re.compile(
    r"/api/(?:health|bootstrap|jobs(?:/[A-Za-z0-9_-]{1,128}(?:/events)?)?|library|presets|settings)"
)
_WRITE = re.compile(r"/api/jobs(?:/[A-Za-z0-9_-]{1,128}/(?:pause|resume|cancel))?")


class DesktopApp:
    def __init__(self, port: int, secret: str):
        self.web = create_app()
        self.host = f"127.0.0.1:{port}"
        self.session = secret.encode("ascii")

    def revoke(self):
        self.session = None

    def allowed(self, scope):
        headers = Headers(scope=scope)
        sessions = headers.getlist("x-kilidown-session")
        session = self.session
        if (
            session is None
            or headers.getlist("host") != [self.host]
            or len(sessions) != 1
            or not secrets.compare_digest(sessions[0].encode("latin1"), session)
        ):
            return False

        path = scope["path"]
        if scope.get("raw_path", path.encode()) != path.encode():
            return False
        origins = headers.getlist("origin")
        if origins and origins != ["http://" + self.host]:
            return False
        if scope["method"] == "GET":
            return bool(_READ.fullmatch(path))
        # The Web guard validates the token value against its own bootstrap state.
        return (
            scope["method"] == "POST"
            and bool(_WRITE.fullmatch(path))
            and bool(origins)
            and len(headers.getlist("x-kilidown-token")) == 1
        )

    async def __call__(self, scope, receive, send):
        if scope["type"] == "lifespan":
            await self.web(scope, receive, send)
        elif scope["type"] == "websocket":
            await send({"type": "websocket.close", "code": 1008})
        elif self.allowed(scope):
            await self.web(scope, receive, send)
        else:
            response = JSONResponse({"ok": False, "error": {"code": "FORBIDDEN"}}, status_code=403)
            await response(scope, receive, send)
