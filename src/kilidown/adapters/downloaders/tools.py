"""Resolve FFmpeg as a pair. The package supplies the policy, never the caller's PATH."""

import hashlib
import json
import os
import platform
import re
import subprocess
import sys
import tomllib
from pathlib import Path

from kilidown.domain import Failure, require

TARGETS = {
    ("win32", "amd64"): "windows-x64",
    ("darwin", "arm64"): "macos-arm64",
    ("darwin", "x86_64"): "macos-x64",
}
NAMES = ("ffmpeg", "ffprobe")
DEV_FALLBACK = Path("C:/ffmpeg/bin")
SOURCE = Path(__file__).resolve()
CHECKOUT = (
    not getattr(sys, "frozen", False)
    and len(SOURCE.parents) > 4
    and SOURCE.parents[3].name == "src"
    and (SOURCE.parents[4] / ".git").exists()
)
ROOT = SOURCE.parents[4] / "scripts/packaging" if CHECKOUT else Path(sys.executable).resolve().parent


class MissingTools(Failure):
    def __init__(self, missing, mode):
        self.missing = missing
        self.mode = mode
        hint = (
            "请修复标准版安装。"
            if mode == "bundled"
            else "请指定可信的同版本 FFmpeg 和 ffprobe 所在绝对目录，或手动补装已核验的组件包。"
        )
        super().__init__("FFMPEG_MISSING", f"缺少 {', '.join(missing)}。{hint}")

    def data(self):
        return super().data() | {"missing": self.missing, "mode": self.mode}


def _local(path):
    require(
        path.is_absolute()
        and not path.drive.startswith("\\\\")
        and ".." not in path.parts
        and "\0" not in str(path)
        and os.pathsep not in str(path),
        "PATH_INVALID",
    )
    for part in reversed([path, *path.parents]):
        require(not part.is_symlink() and not part.is_junction(), "PATH_INVALID")
    return path


def _validate_slot(target, slot):
    error = "TOOLS_LOCK_INVALID"
    require(isinstance(slot, dict) and slot.get("status") in ("pending", "verified"), error)
    require(isinstance(slot.get("version"), str) and slot["version"].strip(), error)
    verified = slot["status"] == "verified"
    for key in ("source", "license", "configuration"):
        value = slot[key]
        require((not verified and value is None) or (isinstance(value, str) and value.strip()), error)
    if verified:
        require("--enable-nonfree" not in slot["configuration"], error)
    files = slot["files"]
    require(isinstance(files, dict) and set(files) == set(NAMES), error)
    for name in NAMES:
        item = files[name]
        expected = name + (".exe" if target == "windows-x64" else "")
        require(isinstance(item, dict) and item["name"] == expected, error)
        size, digest = item["size"], item["sha256"]
        if not verified and size is None and digest is None:
            continue
        require(type(size) is int and size > 0, error)
        require(isinstance(digest, str) and re.fullmatch("[a-f0-9]{64}", digest), error)


def read_lock():
    try:
        lock = json.loads(_local(ROOT / "tools.lock.json").read_text("utf-8"))
        require(lock["schema"] == 1 and lock["edition"] in ("bundled", "external"), "TOOLS_LOCK_INVALID")
        slots = lock["targets"]
        require(isinstance(slots, dict) and set(slots) == set(TARGETS.values()), "TOOLS_LOCK_INVALID")
        for target, slot in slots.items():
            _validate_slot(target, slot)
        return lock
    except OSError, ValueError, TypeError, KeyError:
        raise Failure("TOOLS_LOCK_INVALID") from None


def _check_architecture(stream, target):
    # Only native PE32+ and thin little-endian Mach-O 64 executables are staged.
    header = stream.read(64)
    if target == "windows-x64":
        require(len(header) == 64 and header[:2] == b"MZ", "FFMPEG_ARCH")
        stream.seek(int.from_bytes(header[60:64], "little"))
        pe = stream.read(26)
        require(pe[:6] == b"PE\0\0\x64\x86" and pe[24:] == b"\x0b\x02", "FFMPEG_ARCH")
    else:
        cpu = 0x0100000C if target == "macos-arm64" else 0x01000007
        require(
            len(header) >= 32
            and header[:4] == b"\xcf\xfa\xed\xfe"
            and int.from_bytes(header[4:8], "little") == cpu
            and int.from_bytes(header[12:16], "little") == 2,
            "FFMPEG_ARCH",
        )


def _query(path, option):
    env = {k: v for k, v in os.environ.items() if k.upper() in {"SYSTEMROOT", "WINDIR", "TEMP", "TMP"}}
    env["PATH"] = ""
    try:
        result = subprocess.run(
            [str(path), "-hide_banner", option],
            cwd=path.parent,
            env=env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            check=True,
            timeout=10,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except OSError, subprocess.SubprocessError:
        raise Failure("FFMPEG_PROBE_FAILED", path.name) from None
    return result.stdout.decode("utf-8", "replace")


def _preflight(paths, slot):
    builds = []
    versions = {}
    for name, path in paths.items():
        report = _query(path, "-version")
        version = re.match(rf"{name} version (\S+)", report)
        config = re.search(r"^configuration:\s*(.*)$", report, re.MULTILINE)
        require(version and re.match(r"n?\d+\.\d+", version[1]) and config, "FFMPEG_VERSION")
        builds.append((version[1], config[1].strip()))
        versions[name] = report.splitlines()[0]
    require(builds[0] == builds[1], "FFMPEG_VERSION")
    if slot:
        require(builds[0] == (slot["version"], slot["configuration"]), "FFMPEG_VERSION")
    for name, path in paths.items():
        formats = _query(path, "-formats")
        for flag, required in (("D", {"mp4", "matroska"}), ("E", {"mp4", "matroska", "ipod"})):
            if flag == "E" and name == "ffprobe":
                continue
            available = set()
            for flags, names in re.findall(r"^\s*([DE]+)\s+(\S+)", formats, re.MULTILINE):
                if flag in flags:
                    available.update(names.split(","))
            require(required <= available, "FFMPEG_CAPABILITY", name)
    return versions


def _configured_directory():
    from kilidown.core.template import home, within

    config = home() / "config.toml"
    if not config.is_file():
        return None
    settings = tomllib.loads(within(home(), config).read_text("utf-8-sig")).get("media_tools", {})
    require(isinstance(settings, dict), "PATH_INVALID")
    return settings.get("directory")


def resolve_tools():
    paths, _ = resolve_tools_with_versions()
    return paths


def resolve_tools_with_versions():
    """Return the validated pair and the version lines from this preflight."""
    lock = read_lock()
    target = TARGETS.get((sys.platform, platform.machine().lower()))
    require(target, "FFMPEG_ARCH")
    slot = lock["targets"][target]
    mode = lock["edition"]
    if os.environ.get("KILIDOWN_REQUIRE_BUNDLED"):
        require(mode == "bundled", "TOOLS_LOCK_INVALID")
    elif CHECKOUT and mode == "bundled" and slot["status"] == "pending":
        mode = "dev"
    try:
        if mode == "bundled":
            require(slot["status"] == "verified", "TOOLS_LOCK_PENDING")
            directory = ROOT / "tools" / target
        else:
            configured = _configured_directory()
            if configured is not None:
                require(isinstance(configured, str), "PATH_INVALID")
                directory = Path(configured)
                mode = "external"
            elif mode == "dev" and target == "windows-x64":
                directory = DEV_FALLBACK
            else:
                raise MissingTools(list(NAMES), mode)
        _local(directory)
        paths = {name: _local(directory / slot["files"][name]["name"]) for name in NAMES}
        missing = [name for name, path in paths.items() if not path.is_file()]
        if missing:
            raise MissingTools(missing, mode)
        # Finish both static checks before executing either component.
        for name, path in paths.items():
            item = slot["files"][name]
            size = path.stat().st_size
            require(size > 0, "FFMPEG_SIZE")
            with path.open("rb") as stream:
                if item["sha256"] is not None:
                    require(size == item["size"], "FFMPEG_SIZE")
                    require(
                        hashlib.file_digest(stream, "sha256").hexdigest() == item["sha256"],
                        "FFMPEG_HASH",
                    )
                    stream.seek(0)
                _check_architecture(stream, target)
        versions = _preflight(paths, slot if slot["status"] == "verified" else None)
        return paths, versions
    except OSError, ValueError:
        raise Failure("PATH_INVALID") from None


if __name__ == "__main__":
    read_lock()
