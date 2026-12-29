"""Offline R2 contracts, independent of the application's conftest."""

import asyncio
import importlib
import json
import os
import socket
import subprocess
import sys
import tomllib
from pathlib import Path
from unittest.mock import AsyncMock, Mock

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts/packaging"
TARGETS = ("windows-x64", "macos-arm64", "macos-x64")


@pytest.fixture
def smoke(monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT))
    return importlib.import_module("scripts.packaging.smoke")


def run(script, *args, cwd=ROOT):
    credentials = {
        "WINDOWS_CERT_SHA1",
        "WINDOWS_TIMESTAMP_URL",
        "APPLE_IDENTITY",
        "APPLE_NOTARY_PROFILE",
    }
    env = {k: v for k, v in os.environ.items() if k not in credentials}
    return subprocess.run(
        [sys.executable, "-B", str(SCRIPTS / script), *args],
        capture_output=True,
        text=True,
        timeout=20,
        cwd=cwd,
        env=env,
        check=False,
    )


def test_unique_plans_and_blocked_assembly(tmp_path):
    stage = tmp_path / "dist"
    stage.mkdir()
    version = tomllib.loads((ROOT / "pyproject.toml").read_text("utf-8"))["project"]["version"]
    names = set()
    for target in TARGETS:
        args = ["--target", target, "--stage", str(stage)]
        result = run("assemble.py", *args, "--dry-run", cwd=stage)
        assert result.returncode == 0, result.stderr
        plan = json.loads(result.stdout)
        windows = target == "windows-x64"
        filename = f"Kilidown-{version}-{target}." + ("zip" if windows else "dmg")
        assert plan["artifact"] == filename
        assert plan["files"] == [
            filename + suffix for suffix in ("", ".sha256", ".sbom.json", ".manifest.json")
        ]
        assert names.isdisjoint(plan["files"])
        names.update(plan["files"])
        directory = "Kilidown/" if windows else "Kilidown.app/Contents/MacOS/"
        backend = directory + "kilidown-backend/"
        assert plan["onedir"]["destination"] == backend
        for name in ("ffmpeg", "ffprobe"):
            assert backend + f"tools/{target}/{name}" + (".exe" if windows else "") in plan["layout"]
        assert set(plan["roles"]) == {"cli", "mcp", "server", "worker", "engine", "gate", "probe"}
        assert "tools.lock.json pending" in plan["missing"]
        assert any("missing SHA-256" in issue for issue in plan["missing"])
        assert any("frozen input" in issue for issue in plan["missing"])
        assert ("WINDOWS_CERT_SHA1" if windows else "APPLE_IDENTITY") in plan["missing"]
        assert plan["templates"]["manifest"]["sha256"] is None
        assert plan["templates"]["manifest"]["smoke"] is None
        assert len(plan["templates"]["sbom"]["components"]) == 2
        blocked = run("assemble.py", *args, cwd=stage)
        assert blocked.returncode == 1
        assert json.loads(blocked.stdout) == plan
        assert not list(stage.iterdir())


@pytest.mark.parametrize("target", ["linux-x64", "windows-arm64", "other"])
def test_unknown_target(target):
    assert run("assemble.py", "--target", target, "--dry-run").returncode == 2
    assert run("sign.py", "--target", target).returncode == 2


@pytest.mark.parametrize("target", TARGETS)
def test_unsigned(target):
    result = run("sign.py", "--target", target)
    assert result.returncode == 1
    plan = json.loads(result.stdout)
    assert plan["missing"] and plan["verified"] is False
    commands = plan["commands"]
    if target == "windows-x64":
        assert "/tr" in commands[0]
        assert commands[1][:4] == ["signtool", "verify", "/pa", "/all"]
    else:
        assert any(cmd[:3] == ["xcrun", "notarytool", "submit"] and "--wait" in cmd for cmd in commands)
        assert any(cmd[:3] == ["xcrun", "stapler", "validate"] for cmd in commands)
        assert any(cmd[:4] == ["codesign", "--verify", "--deep", "--strict"] for cmd in commands)


def test_self_check_and_rejected_messages(smoke):
    assert run("smoke.py", "--self-check").returncode == 0
    with pytest.raises(ValueError):
        smoke.check_initialize({"jsonrpc": "2.0", "id": 1, "error": {}, "result": {}})
    with pytest.raises(ValueError):
        smoke.check_ready({"instance": "a", "v": 1, "pid": 12, "port": True}, "a", 12)


def test_isolated_commands(smoke, tmp_path, monkeypatch):
    monkeypatch.setenv("PYTHONPATH", "source")
    monkeypatch.setenv("APPLE_NOTARY_PROFILE", "private")
    backend = tmp_path / "folder with spaces" / "kilidown-backend"
    child = Mock(pid=25, returncode=0)
    child.stdin.drain = AsyncMock()
    child.stdout.read = AsyncMock(return_value=b"")
    child.wait = AsyncMock(return_value=0)
    doctor = {
        "home": str(tmp_path / "state"),
        "sqlite_source_id": "id",
        "tools": dict.fromkeys(("ffmpeg", "ffprobe", "yutto", "yt-dlp")),
    }
    child.stdout.readline = AsyncMock(
        side_effect=[
            json.dumps({"command": "doctor", "ok": True, "data": doctor}),
            json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": 1,
                    "result": {
                        "protocolVersion": smoke.PROTOCOL,
                        "serverInfo": {"name": "kilidown"},
                        "capabilities": {"tools": {}},
                    },
                }
            ),
            json.dumps({"instance": "instance", "v": 1, "port": 12345, "pid": 25}),
        ]
    )
    launch = AsyncMock(return_value=child)
    monkeypatch.setattr(asyncio, "create_subprocess_exec", launch)
    monkeypatch.setattr(smoke.secrets, "token_hex", Mock(side_effect=["instance", "secret"]))
    health, released = Mock(), Mock()
    monkeypatch.setattr(smoke, "health", health)
    monkeypatch.setattr(smoke, "check_released", released)
    asyncio.run(smoke.smoke(backend, tmp_path))
    assert [call.args for call in launch.await_args_list] == [
        (str(backend), "cli", "doctor", "--json"),
        (str(backend), "mcp"),
        (str(backend), "server"),
    ]
    for call in launch.await_args_list:
        assert not call.kwargs.get("shell") and call.kwargs["cwd"] == tmp_path
        env = call.kwargs["env"]
        assert not env["PATH"] and "PYTHONPATH" not in env and "APPLE_NOTARY_PROFILE" not in env
        for key in (
            "TEMP",
            "TMP",
            "TMPDIR",
            "KILIDOWN_HOME",
            "HOME",
            "USERPROFILE",
            "APPDATA",
            "LOCALAPPDATA",
        ):
            assert Path(env[key]).is_relative_to(tmp_path)
            assert Path(env[key]).drive.upper() != "C:"
    assert json.loads(child.stdin.write.call_args_list[0].args[0])["method"] == "initialize"
    health.assert_called_once_with(12345, "secret", "id")
    released.assert_called_once_with(12345)


def test_port_release(smoke):
    with socket.socket() as listener:
        listener.bind((smoke.LOOPBACK, 0))
        listener.listen()
        port = listener.getsockname()[1]
        with pytest.raises(ValueError):
            smoke.check_released(port)
    smoke.check_released(port)


@pytest.mark.skipif(os.name != "nt", reason="Windows volume guard")
def test_system_drive_rejected():
    result = run("smoke.py", "--backend", "absent", "--work-root", "C:/")
    assert result.returncode == 2 and "non-C work root" in result.stderr
