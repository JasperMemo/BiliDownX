"""Shared argv contract. Only gate may delegate, and only to a named engine."""

import os
import subprocess
import sys
from collections.abc import Sequence
from enum import StrEnum
from pathlib import Path

from kilidown.domain import Failure


class Role(StrEnum):
    SERVER = "server"
    CLI = "cli"
    MCP = "mcp"
    WORKER = "worker"
    GATE = "gate"
    ENGINE = "engine"
    PROBE = "probe"


_ENGINES = ("yutto", "yt-dlp")
_NO_ARGS = (Role.SERVER, Role.MCP, Role.WORKER)
# Only options emitted by the guest adapters. In particular no exec, plugins,
# update, external downloader, arbitrary config or postprocessor commands.
_OPTIONS = {
    "yutto": {
        "--config",
        "--proxy",
        "--dir",
        "--tmp-dir",
        "--subpath-template",
        "--ffmpeg-path",
        "--no-progress",
        "--no-color",
        "--no-cover",
        "--no-danmaku",
        "--no-subtitle",
        "--no-chapter-info",
        "--num-workers",
        "--fetch-workers",
        "--jobs",
        "--audio-quality",
        "--audio-only",
        "--output-format-audio-only",
        "--video-quality",
        "--output-format",
        "--vcodec",
        "--download-vcodec-priority",
        "--login-strict",
        "--vip-strict",
    },
    "yt-dlp": {
        "--ignore-config",
        "--no-plugin-dirs",
        "--no-cache-dir",
        "--no-playlist",
        "--no-update",
        "--use-extractors",
        "--proxy",
        "--continue",
        "--no-overwrites",
        "--retries",
        "--fragment-retries",
        "--socket-timeout",
        "--ffmpeg-location",
        "--newline",
        "--no-progress",
        "--paths",
        "-o",
        "-f",
        "--merge-output-format",
    },
}


def _validate_engine(name: str, args: list[str]) -> None:
    if any(arg.startswith("-") and arg not in _OPTIONS[name] for arg in args):
        raise ValueError("Unsupported engine option")
    if name == "yt-dlp" and args[:5] != [
        "--ignore-config",
        "--no-plugin-dirs",
        "--no-cache-dir",
        "--no-playlist",
        "--no-update",
    ]:
        raise ValueError("Missing isolated yt-dlp options")
    if name == "yutto" and (
        args[:1] != ["download"]
        or len(args) < 4
        or args[2] != "--config"
        or args.count("--config") != 1
        or not Path(args[3]).is_absolute()
        or Path(args[3]).name != "isolated.toml"
    ):
        raise ValueError("Expected isolated yutto config")

    option = "--ffmpeg-path" if name == "yutto" else "--ffmpeg-location"
    if args.count(option) != 1:
        raise ValueError("Expected one media tool location")
    index = args.index(option) + 1
    if index >= len(args) or not Path(args[index]).is_absolute():
        raise ValueError("Expected an absolute tool path")


def _check_runtime_paths(name: str, args: list[str]) -> None:
    # R0 preflight starts subprocesses. Only run it after the gate releases the engine.
    from kilidown.adapters.downloaders.tools import resolve_tools

    if name == "yutto":
        config = Path.cwd() / "isolated.toml"
        if (
            args[3] != str(config)
            or config.resolve() != config
            or config.read_bytes().strip() != b"# isolated"
        ):
            raise ValueError("Unexpected config")
    option = "--ffmpeg-path" if name == "yutto" else "--ffmpeg-location"
    tool = resolve_tools()["ffmpeg"]
    expected = tool if name == "yutto" else tool.parent
    index = args.index(option) + 1
    if not expected.is_absolute() or args[index] != str(expected):
        raise ValueError("Unexpected media tool location")


def parse_role(argv: Sequence[str]) -> tuple[Role, list[str]]:
    if not argv or isinstance(argv, (str, bytes)):
        raise ValueError("Expected a role")
    role = Role(argv[0])
    args = list(argv[1:])
    if any(not isinstance(arg, str) or "\0" in arg or arg.startswith(("-c", "-m")) for arg in args):
        raise ValueError("Invalid role argument")
    if role in _NO_ARGS and args:
        raise ValueError("Role takes no arguments")
    if role in (Role.GATE, Role.ENGINE, Role.PROBE):
        if not args or args[0] not in _ENGINES:
            raise ValueError("Expected a fixed engine name")
        if role == Role.PROBE and len(args) != 1:
            raise ValueError("Unexpected probe arguments")
        if role != Role.PROBE:
            _validate_engine(args[0], args[1:])
    if role == Role.CLI and args and ("/" in args[0] or "\\" in args[0] or ":" in args[0]):
        raise ValueError("Expected a CLI command")
    return role, args


def role_command(role: Role | str, args: Sequence[str] = (), *, frozen: bool = False) -> list[str]:
    """Pass this list directly to Popen. Simulation can only enable frozen mode."""
    if isinstance(args, (str, bytes)):
        raise TypeError("Expected an argument sequence")
    role, tail = parse_role([role, *args])
    executable = Path(sys.executable)
    if not executable.is_absolute() or not executable.is_file():
        raise ValueError("Expected an absolute executable")
    prefix = [str(executable)]
    if frozen or getattr(sys, "frozen", False):
        root = Path(getattr(sys, "_MEIPASS", executable.parent))
        if executable.resolve(strict=True) != executable or executable.parent != root:
            raise ValueError("Unexpected executable redirect")
    else:
        prefix.extend(["-B", "-I", "-m", "kilidown.core.roles"])
    return [*prefix, role.value, *tail]


def _gate(args: list[str]) -> int:
    # The worker binds the Job before releasing this pipe. On macOS monitor
    # the pipe from outside the engine group, as in ports.processes._GATE.
    if os.read(0, 1) != b"1":
        return 1
    command = role_command(Role.ENGINE, args)
    if sys.platform == "win32":
        return subprocess.call(command, stdin=subprocess.DEVNULL)
    import select
    import signal
    from contextlib import suppress

    engine = subprocess.Popen(command, stdin=subprocess.DEVNULL, process_group=0)
    try:
        while engine.poll() is None:
            if select.select([0], [], [], 0.1)[0] and not os.read(0, 1):
                break
    finally:
        with suppress(ProcessLookupError):
            os.killpg(engine.pid, signal.SIGKILL)
        engine.wait()
    return engine.returncode


def main() -> int:
    try:
        role, args = parse_role(sys.argv[1:])
        if role == Role.ENGINE:
            _check_runtime_paths(args[0], args[1:])
    except Failure, OSError, ValueError:
        print("Invalid backend invocation", file=sys.stderr)
        return 2

    sys.argv[1:] = args
    if role == Role.SERVER:
        import logging

        logging.disable(logging.CRITICAL)
        try:
            from kilidown.entrypoints.desktop.__main__ import run

            if getattr(sys, "frozen", False):
                os.chdir(sys._MEIPASS)
            return run()
        except Exception:  # noqa: BLE001 - keep handshake details off both streams
            print("Sidecar startup or transport failure", file=sys.stderr)
            return 1
    if role in (Role.CLI, Role.MCP):
        from kilidown.entrypoints.cli import main as cli

        if role == Role.MCP:
            sys.argv[1:] = ["mcp", "serve"]
        return cli() or 0
    if role == Role.WORKER:
        from kilidown.adapters.auth import secure_logs
        from kilidown.core.worker import Worker

        secure_logs()
        Worker().run()
    elif role == Role.GATE:
        return _gate(args)
    elif role == Role.PROBE:
        from importlib.metadata import version

        if args[0] == "yutto":
            import yutto._core  # noqa: F401
        else:
            import yt_dlp  # noqa: F401
        print(version(args[0]))
    elif role == Role.ENGINE:
        sys.argv[:] = args
        if args[0] == "yutto":
            from kilidown.adapters.downloaders.yutto_cli import main as run_engine
        else:
            from yt_dlp import main as run_engine
        run_engine()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
