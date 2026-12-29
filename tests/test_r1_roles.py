import ast
import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from kilidown.core import roles
from kilidown.core.roles import Role, parse_role, role_command

ROOT = Path(__file__).resolve().parents[1]
PACKAGING = ROOT / "scripts/packaging"


def engine_args(directory):
    return [
        "yt-dlp",
        "--ignore-config",
        "--no-plugin-dirs",
        "--no-cache-dir",
        "--no-playlist",
        "--no-update",
        "--ffmpeg-location",
        str(directory),
        "https://www.bilibili.com/video/av1",
    ]


@pytest.mark.parametrize("role", list(Role))
def test_commands(role, tmp_path, monkeypatch):
    assert set(Role) == {"server", "cli", "mcp", "worker", "gate", "engine", "probe"}
    args = {
        Role.CLI: ["doctor", "--json"],
        Role.ENGINE: engine_args(tmp_path),
        Role.GATE: engine_args(tmp_path),
        Role.PROBE: ["yutto"],
    }.get(role, [])
    assert parse_role([role.value, *args]) == (role, args)
    dev = role_command(role, args)
    assert dev == [sys.executable, "-B", "-I", "-m", "kilidown.core.roles", role.value, *args]
    expected = [sys.executable, role.value, *args]
    assert role_command(role, args, frozen=True) == expected
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    assert role_command(role, args, frozen=False) == expected


@pytest.mark.parametrize(
    "argv",
    [
        [],
        ["-m", "os"],
        ["-c", "pass"],
        ["other"],
        ["cli", "-cpass"],
        ["cli", "--", "-m"],
        ["server", "server"],
        ["mcp", "--json"],
        ["worker", "worker"],
        ["gate", "gate"],
        ["gate", sys.executable, "server"],
        ["engine", "engine"],
        ["engine", "../yutto"],
        ["probe", "yutto", "-c"],
        ["probe", sys.executable],
        ["cli", "../other.exe"],
        ["engine", "yt-dlp", "--exec", "other"],
        ["engine", "yutto", "-m", "os"],
    ],
)
def test_reject_before_dispatch(argv, monkeypatch, capsys):
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "argv", [sys.executable, *argv])
    if argv:
        with pytest.raises(ValueError):
            role_command(argv[0], argv[1:])
    assert roles.main() == 2
    assert capsys.readouterr().out == ""


def test_executable_boundary(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path), raising=False)
    with pytest.raises(ValueError):
        role_command("worker", frozen=True)
    monkeypatch.setattr(sys, "executable", "../backend")
    with pytest.raises(ValueError):
        role_command("worker", frozen=True)
    monkeypatch.setattr(sys, "executable", str(tmp_path / "missing"))
    with pytest.raises(ValueError):
        role_command("worker", frozen=True)


def test_engine_r0_boundary(tmp_path, monkeypatch):
    from kilidown.adapters.downloaders import tools

    args = engine_args(tmp_path)
    monkeypatch.setattr(tools, "resolve_tools", lambda: {"ffmpeg": tmp_path / "trusted/ffmpeg"})
    monkeypatch.setattr(sys, "argv", [sys.executable, "engine", *args])
    assert roles.main() == 2
    for tail in (["--exec", "other"], ["--ffmpeg-location", str(tmp_path)], ["-c"]):
        with pytest.raises(ValueError):
            role_command("gate", [*args, *tail], frozen=True)
    with pytest.raises(ValueError):
        role_command("engine", engine_args("../tools"), frozen=True)


def test_gate_can_only_release_engine(tmp_path, monkeypatch):
    args = engine_args(tmp_path)
    monkeypatch.setattr(sys, "argv", [sys.executable, "gate", *args])
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(roles.os, "read", lambda fd, n: b"1")
    calls = []
    monkeypatch.setattr(subprocess, "call", lambda argv, **kw: calls.append((argv, kw)) or 0)
    monkeypatch.setattr(sys, "platform", "win32")
    assert roles.main() == 0
    assert calls == [([sys.executable, "engine", *args], {"stdin": subprocess.DEVNULL})]


def test_mcp_stdout(monkeypatch, capsys):
    calls = []
    monkeypatch.setitem(
        sys.modules, "kilidown.entrypoints.cli", SimpleNamespace(main=lambda: calls.append(sys.argv[1:]))
    )
    monkeypatch.setattr(sys, "argv", [sys.executable, "mcp"])
    assert roles.main() == 0
    assert calls == [["mcp", "serve"]]
    assert capsys.readouterr().out == ""


def test_dev_probe_and_packaging_entry():
    from importlib.metadata import version

    for command in (
        role_command("probe", ["yutto"]),
        [sys.executable, "-B", "-I", str(PACKAGING / "roles.py"), "probe", "yutto"],
    ):
        result = subprocess.run(
            command, shell=False, capture_output=True, text=True, timeout=15, check=True
        )
        assert result.stdout.strip() == version("yutto")
    for file in (Path(roles.__file__), PACKAGING / "roles.py"):
        assert not any(
            isinstance(node, ast.keyword) and node.arg == "shell"
            for node in ast.walk(ast.parse(file.read_text("utf8")))
        )


def test_directory_spec():
    tree = ast.parse((PACKAGING / "backend.spec").read_text("utf8"))
    calls = {
        node.func.id: node
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
    }
    assert {
        "Analysis",
        "PYZ",
        "EXE",
        "COLLECT",
        "copy_metadata",
        "collect_dynamic_libs",
        "collect_submodules",
    } <= calls.keys()
    assert "onefile" not in ast.unparse(tree).lower()
    for name in ("EXE", "COLLECT"):
        options = {kw.arg: kw.value for kw in calls[name].keywords}
        assert ast.literal_eval(options["upx"]) is False
        if name == "EXE":
            assert ast.literal_eval(options["exclude_binaries"]) is True
            assert ast.literal_eval(options["console"]) is True
            assert ast.literal_eval(options["contents_directory"]) == "."
    values = {
        node.targets[0].id: node.value
        for node in tree.body
        if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name)
    }
    targets = ast.literal_eval(values["targets"])
    assert (
        set(targets.values())
        == set(json.loads((PACKAGING / "targets.json").read_text())["targets"])
        == {"windows-x64", "macos-arm64", "macos-x64"}
    )
    assert set(ast.literal_eval(values["bridges"])) == {"windows", "macos"}
    assert {"demo", "mock", "test", "tests", "credentials", "cookies", "user_data", ".kilidown"} <= set(
        ast.literal_eval(values["excluded"])
    )
    distributions = next(
        ast.literal_eval(node.iter)
        for node in tree.body
        if isinstance(node, ast.For) and ast.unparse(node.target) == "distribution"
    )
    assert {"kilidown", "yutto", "biliass", "curl-cffi", "Pillow", "certifi", "mcp", "yt-dlp"} <= set(
        distributions
    )
    assets = ast.literal_eval(values["assets"])
    assert "index.html" in assets["web"] and "app.js" in assets["web/js"]
    for folder, files in assets.items():
        for name in files:
            assert (ROOT / folder / name).is_file()
            assert not any(word in name for word in ("demo", "mock", "test", "credential", "cookie"))
