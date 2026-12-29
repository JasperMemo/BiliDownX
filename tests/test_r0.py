"""Synthetic headers and process responses exercise policy without launching fixture binaries."""

import hashlib
import io
import json
import subprocess
from pathlib import Path

import pytest

from kilidown.adapters.downloaders import binary, tools
from kilidown.core.template import home
from kilidown.domain import Failure


def pe(machine=b"\x64\x86"):
    return b"MZ" + bytes(58) + (64).to_bytes(4, "little") + b"PE\0\0" + machine + bytes(18) + b"\x0b\x02"


def configure(directory):
    (home() / "config.toml").write_text(
        "[media_tools]\ndirectory = " + json.dumps(str(directory)), encoding="utf8"
    )


def save(root, lock):
    (root / "tools.lock.json").write_text(json.dumps(lock), encoding="utf8")


@pytest.fixture
def pair(tmp_path, monkeypatch):
    lock = tools.read_lock()
    slot = lock["targets"]["windows-x64"]
    lock["edition"] = "bundled"
    slot.update(
        status="verified", source="fixture", license="fixture", configuration="--fixture", version="9.1"
    )
    directory = tmp_path / "tools/windows-x64"
    directory.mkdir(parents=True)
    for name, item in slot["files"].items():
        data = pe() + name.encode()
        (directory / item["name"]).write_bytes(data)
        item.update(size=len(data), sha256=hashlib.sha256(data).hexdigest())
    save(tmp_path, lock)
    monkeypatch.setattr(tools, "ROOT", tmp_path)
    monkeypatch.setattr(tools, "CHECKOUT", False)
    monkeypatch.delenv("KILIDOWN_REQUIRE_BUNDLED", raising=False)
    monkeypatch.setattr(tools, "_query", lambda *_: pytest.fail("unexpected process launch"))
    return directory, lock


def reports(path, option):
    if option == "-version":
        return f"{path.stem} version 9.1 Copyright\nconfiguration: --fixture\n"
    assert option == "-formats"
    return " D  mov,mp4,m4a  Input\n DE matroska  MKV\n E  mp4  MP4\n E  ipod  M4A\n"


def test_lock_contract():
    lock = tools.read_lock()
    assert set(lock["targets"]) == {"windows-x64", "macos-arm64", "macos-x64"}
    for slot in lock["targets"].values():
        assert set(slot["files"]) == {"ffmpeg", "ffprobe"}


REAL_QUERY = tools._query


def test_bundled_ignores_path_and_user_selection(pair, tmp_path, monkeypatch):
    monkeypatch.setattr(tools, "_query", REAL_QUERY)
    # Exercise the real argv builder with a mocked OS boundary.
    directory = tmp_path / "fake PATH"
    directory.mkdir()
    for name in tools.NAMES:
        (directory / f"{name}.exe").write_bytes(b"trap")
    monkeypatch.setenv("PATH", str(directory))
    configure(directory)
    calls = []

    def run(argv, **kwargs):
        path = Path(argv[0])
        assert path.is_absolute() and path.parent == tmp_path / "tools/windows-x64"
        assert kwargs["env"]["PATH"] == "" and not kwargs.get("shell")
        assert kwargs["cwd"] == path.parent and kwargs["timeout"] > 0
        calls.append(path.stem)
        return subprocess.CompletedProcess(argv, 0, reports(path, argv[-1]).encode())

    monkeypatch.setattr(subprocess, "run", run)
    assert binary("ffmpeg") == str(pair[0] / "ffmpeg.exe")
    assert set(calls) == set(tools.NAMES)


@pytest.mark.parametrize(
    "problem,code",
    [
        ("missing", "FFMPEG_MISSING"),
        ("size", "FFMPEG_SIZE"),
        ("hash", "FFMPEG_HASH"),
        ("name", "TOOLS_LOCK_INVALID"),
        ("unlocked", "TOOLS_LOCK_INVALID"),
        ("nonfree", "TOOLS_LOCK_INVALID"),
        ("arch", "FFMPEG_ARCH"),
    ],
)
def test_reject_before_either_executes(pair, tmp_path, problem, code):
    directory, lock = pair
    slot = lock["targets"]["windows-x64"]
    item = slot["files"]["ffprobe"]
    path = directory / item["name"]
    if problem == "missing":
        path.unlink()
    elif problem == "size":
        item["size"] += 1
    elif problem == "hash":
        path.write_bytes(path.read_bytes()[:-1] + b"!")
    elif problem == "name":
        item["name"] = "../ffprobe.exe"
    elif problem == "unlocked":
        item["sha256"] = None
    elif problem == "nonfree":
        slot["configuration"] = "--enable-nonfree"
    else:
        data = pe(b"\x64\xaa") + b"ffprobe"
        path.write_bytes(data)
        item["sha256"] = hashlib.sha256(data).hexdigest()
    save(tmp_path, lock)
    with pytest.raises(Failure) as error:
        binary("ffmpeg")
    assert error.value.code == code


@pytest.mark.parametrize("target,cpu", [("macos-arm64", 0x0100000C), ("macos-x64", 0x01000007)])
def test_macho(target, cpu):
    header = b"\xcf\xfa\xed\xfe" + cpu.to_bytes(4, "little") + bytes(4) + b"\x02" + bytes(19)
    tools._check_architecture(io.BytesIO(header), target)
    other = "macos-arm64" if target == "macos-x64" else "macos-x64"
    with pytest.raises(Failure, match="FFMPEG_ARCH"):
        tools._check_architecture(io.BytesIO(header), other)


@pytest.mark.parametrize("ci", [False, True])
def test_pending_release_never_uses_dev(pair, tmp_path, monkeypatch, ci):
    directory, lock = pair
    monkeypatch.setattr(tools, "DEV_FALLBACK", directory)
    monkeypatch.setattr(tools, "CHECKOUT", ci)
    if ci:
        monkeypatch.setenv("KILIDOWN_REQUIRE_BUNDLED", "1")
    lock["targets"]["windows-x64"]["status"] = "pending"
    save(tmp_path, lock)
    with pytest.raises(Failure, match="TOOLS_LOCK_PENDING"):
        binary("ffprobe")


@pytest.fixture
def lite(pair, tmp_path, monkeypatch):
    directory, lock = pair
    lock["edition"] = "external"
    slot = lock["targets"]["windows-x64"]
    slot["status"] = "pending"
    for item in slot["files"].values():
        item.update(size=None, sha256=None)
    save(tmp_path, lock)
    selected = tmp_path / "chosen tools"
    directory.rename(selected)
    monkeypatch.setenv("PATH", str(selected))
    return selected


def test_lite_prompts_and_selection(lite, monkeypatch):
    with pytest.raises(tools.MissingTools) as error:
        binary("ffmpeg")
    data = error.value.data()
    assert data["missing"] == ["ffmpeg", "ffprobe"] and data["mode"] == "external"
    assert "补装" in data["message"]
    configure(lite)
    monkeypatch.setattr(tools, "_query", reports)
    assert binary("ffprobe") == str(lite / "ffprobe.exe")
    (lite / "ffmpeg.exe").unlink()
    with pytest.raises(tools.MissingTools) as error:
        binary("ffprobe")
    assert error.value.data()["missing"] == ["ffmpeg"]


@pytest.mark.parametrize("directory", ["relative", r"\\server\share\bin", r"D:\bin\..\other"])
def test_lite_local_only(lite, directory):
    configure(directory)
    with pytest.raises(Failure, match="PATH_INVALID"):
        binary("ffprobe")


@pytest.mark.parametrize(
    "option,code", [("-formats", "FFMPEG_CAPABILITY"), ("-version", "FFMPEG_VERSION")]
)
def test_lite_preflight(lite, monkeypatch, option, code):
    configure(lite)

    def mismatch(path, arg):
        if path.stem == "ffprobe" and arg == option:
            return "ffprobe version 8.0\nconfiguration: --fixture\n"
        return reports(path, arg)

    monkeypatch.setattr(tools, "_query", mismatch)
    with pytest.raises(Failure) as error:
        binary("ffmpeg")
    assert error.value.code == code


def test_dev_fallback_is_explicit_and_read_only(lite, tmp_path, monkeypatch):
    lock = tools.read_lock()
    lock["edition"] = "bundled"
    save(tmp_path, lock)
    monkeypatch.setattr(tools, "CHECKOUT", True)
    monkeypatch.setattr(tools, "DEV_FALLBACK", lite)
    monkeypatch.setattr(tools, "_query", reports)
    before = {p: p.read_bytes() for p in lite.iterdir()}
    assert binary("ffmpeg") == str(lite / "ffmpeg.exe")
    assert before == {p: p.read_bytes() for p in lite.iterdir()}
