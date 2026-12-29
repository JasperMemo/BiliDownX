"""Probe a native onedir backend from a clean directory, or check protocol fixtures offline."""

import argparse
import asyncio
import errno
import json
import os
import secrets
import socket
import sys
import tempfile
from contextlib import asynccontextmanager, closing
from http.client import HTTPConnection, HTTPException
from pathlib import Path

from kilidown.core.roles import Role, parse_role

PROTOCOL = "2025-11-25"
LOOPBACK = "127.0.0.1"


def isolated_env(root):
    env = {k: v for k, v in os.environ.items() if k.upper() in {"SYSTEMROOT", "WINDIR"}}
    for key in (
        "TEMP",
        "TMP",
        "TMPDIR",
        "HOME",
        "USERPROFILE",
        "APPDATA",
        "LOCALAPPDATA",
        "XDG_CACHE_HOME",
        "XDG_CONFIG_HOME",
        "XDG_DATA_HOME",
    ):
        env[key] = str(root)
    env.update(PATH="", KILIDOWN_HOME=str(root / "state"), PYTHONDONTWRITEBYTECODE="1")
    return env


def check_initialize(message):
    result = message["result"]
    if (
        message["jsonrpc"] != "2.0"
        or type(message["id"]) is not int
        or message["id"] != 1
        or "error" in message
        or result["protocolVersion"] != PROTOCOL
        or result["serverInfo"]["name"] != "kilidown"
        or not isinstance(result["capabilities"]["tools"], dict)
    ):
        raise ValueError("invalid MCP initialization")


def check_ready(message, instance, pid):
    port = message["port"]
    if (
        type(port) is not int
        or not 1 <= port <= 65535
        or type(message["v"]) is not int
        or type(message["pid"]) is not int
        or message != {"v": 1, "instance": instance, "pid": pid, "port": port}
    ):
        raise ValueError("invalid sidecar identity")
    return port


def health(port, secret, sqlite_id):
    for headers, expected in (({}, 403), ({"X-Kilidown-Session": secret}, 200)):
        with closing(HTTPConnection(LOOPBACK, port, timeout=15)) as client:
            client.request("GET", "/api/health", headers=headers)
            response = client.getresponse()
            if response.status != expected:
                raise ValueError("unexpected health status")
            if expected == 200:
                body = json.load(response)
                data = body["data"]
                if (
                    body["ok"] is not True
                    or data["status"] != "ok"
                    or data["ffmpeg_available"] is not True
                    or data["sqlite_source_id"] != sqlite_id
                ):
                    raise ValueError("unhealthy sidecar")


def check_released(port):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.settimeout(3)
        if probe.connect_ex((LOOPBACK, port)) != errno.ECONNREFUSED:
            raise ValueError("port release unconfirmed")


@asynccontextmanager
async def process(backend, root, *argv):
    role, tail = parse_role(argv)
    child = await asyncio.create_subprocess_exec(
        str(backend),
        role.value,
        *tail,
        cwd=root,
        env=isolated_env(root),
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
    )
    try:
        async with asyncio.timeout(90):
            yield child
            child.stdin.close()
            if await child.stdout.read(1) or await child.wait() != 0:
                raise ValueError(f"{role} failed or emitted unexpected stdout")
    finally:
        if child.returncode is None:
            child.kill()
            await child.communicate()


async def exchange(child, frame):
    child.stdin.write(json.dumps(frame).encode() + b"\n")
    await child.stdin.drain()
    return json.loads(await child.stdout.readline())


async def smoke(backend, root):
    state = root / "state"
    state.mkdir()
    output = json.dumps(str(root / "output"), ensure_ascii=False)
    (state / "config.toml").write_text(f"[roots]\ndefault = {output}\n", encoding="utf-8")
    async with process(backend, root, Role.CLI, "doctor", "--json") as child:
        child.stdin.close()
        doctor = json.loads(await child.stdout.readline())
        data = doctor["data"]
        if (
            doctor["ok"] is not True
            or doctor["command"] != "doctor"
            or not data["sqlite_source_id"]
            or Path(data["home"]) != state
            or not {"ffmpeg", "ffprobe", "yutto", "yt-dlp"} <= data["tools"].keys()
        ):
            raise ValueError("invalid doctor report")

    async with process(backend, root, Role.MCP) as child:
        params = {
            "protocolVersion": PROTOCOL,
            "capabilities": {},
            "clientInfo": {"name": "kilidown-smoke", "version": "1"},
        }
        reply = await exchange(
            child, {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": params}
        )
        check_initialize(reply)
        child.stdin.write(b'{"jsonrpc":"2.0","method":"notifications/initialized","params":{}}\n')
        await child.stdin.drain()

    async with process(backend, root, Role.SERVER) as child:
        instance, secret = secrets.token_hex(12), secrets.token_hex(32)
        ready = await exchange(child, {"v": 1, "instance": instance, "secret": secret})
        port = check_ready(ready, instance, child.pid)
        await asyncio.to_thread(health, port, secret, data["sqlite_source_id"])
    check_released(port)


def self_check():
    result = {
        "protocolVersion": PROTOCOL,
        "serverInfo": {"name": "kilidown"},
        "capabilities": {"tools": {}},
    }
    reply = {"jsonrpc": "2.0", "id": 1, "result": result}
    check_initialize(reply)
    ready = {"v": 1, "instance": "offline", "pid": 42, "port": 12345}
    check_ready(ready, "offline", 42)
    for check, args in ((check_initialize, (reply | {"id": 2},)), (check_ready, (ready, "other", 42))):
        try:
            check(*args)
        except ValueError:
            continue
        raise ValueError("accepted invalid protocol fixture")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--self-check", action="store_true")
    mode.add_argument("--backend", type=Path)
    parser.add_argument("--work-root", type=Path, default=Path.cwd() / ".kilidown-tmp")
    args = parser.parse_args()
    try:
        if args.self_check:
            self_check()
            print("Offline protocol self-check passed")
            return 0
        base = args.work_root.resolve()
        if os.name == "nt" and (base.drive.upper() == "C:" or len(base.drive) != 2):
            parser.error("expected a local non-C work root")
        backend = args.backend.resolve(strict=True)
        expected = "kilidown-backend.exe" if os.name == "nt" else "kilidown-backend"
        if backend.name != expected or not backend.is_file():
            parser.error("expected a frozen kilidown-backend executable")
        base.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=base) as directory:
            asyncio.run(smoke(backend, Path(directory)))
    except (ValueError, TypeError, KeyError, AttributeError, OSError, HTTPException) as exc:
        print(f"Smoke failed: {type(exc).__name__}", file=sys.stderr)
        return 1
    print("Native doctor, MCP, protected health and port release passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
