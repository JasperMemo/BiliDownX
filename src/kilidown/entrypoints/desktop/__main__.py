"""One JSON line on a private pipe, then a stop line or EOF. Secrets use 64 hex digits."""

import json
import logging
import os
import re
import socket
import stat
import sys
import threading

import uvicorn

from . import DesktopApp


def handshake():
    if len(sys.argv) != 1 or not stat.S_ISFIFO(os.fstat(0).st_mode):
        raise ValueError
    line = sys.stdin.buffer.readline(1025)
    if len(line) > 1024 or not line.endswith(b"\n"):
        raise ValueError
    frame = json.loads(line)
    if (
        not isinstance(frame, dict)
        or frame.keys() != {"v", "instance", "secret"}
        or type(frame["v"]) is not int
        or frame["v"] != 1
        or not re.fullmatch(r"[a-f0-9]{64}", frame["secret"])
        or not re.fullmatch(r"[A-Za-z0-9_-]{1,48}", frame["instance"])
    ):
        raise ValueError
    return frame["instance"], frame["secret"]


def run():
    instance, secret = handshake()
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
        app = DesktopApp(port, secret)

        class Server(uvicorn.Server):
            async def main_loop(self):
                # Uvicorn enters this hook after create_server has started listening.
                ready = {"v": 1, "instance": instance, "port": port, "pid": os.getpid()}
                print(json.dumps(ready), flush=True)
                await super().main_loop()

        config = uvicorn.Config(
            app,
            host="127.0.0.1",
            port=port,
            workers=1,
            reload=False,
            proxy_headers=False,
            access_log=False,
            log_config=None,
            ws="none",
            timeout_graceful_shutdown=1,
        )
        server = Server(config)

        def watch_pipe():
            try:
                # The only remaining command is stop. Fail closed on malformed input.
                sys.stdin.buffer.readline(128)
            finally:
                app.revoke()
                server.should_exit = True

        threading.Thread(target=watch_pipe, daemon=True).start()
        server.run(sockets=[listener])
        return 0 if server.started else 1


if __name__ == "__main__":
    logging.disable(logging.CRITICAL)
    try:
        result = run()
    except Exception:  # noqa: BLE001 - never expose exception details across the pipe boundary
        print("Sidecar startup or transport failure", file=sys.stderr)
        result = 1
    sys.exit(result)
