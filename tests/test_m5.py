"""Standalone import and platform contracts for the shared client and Web API."""

import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from kilidown.core import client


def test_darwin_import_without_win32():
    script = """
import runpy
import sys
# Bind the host stdlib proxy backend before simulating macOS on Windows.
import urllib.request

for name in ("pywintypes", "win32api", "win32con", "win32file", "win32job",
             "win32crypt", "win32security"):
    sys.modules[name] = None
sys.platform = "darwin"
from kilidown.core import client
from kilidown.entrypoints import web
runpy.run_path("tests/conftest.py")
runpy.run_path("tests/test_interfaces.py")
assert client.launch_options() == {"start_new_session": True}
assert "Keychain" in web.vault_description()
assert client._worker_errors() == (OSError, client.Failure)
"""
    subprocess.run(
        [sys.executable, "-B", "-I", "-c", script],
        cwd=Path(__file__).resolve().parents[1],
        check=True,
        timeout=20,
    )


@pytest.mark.parametrize("missing", [False, True])
def test_free_space_on_authorized_volume(tmp_path, monkeypatch, missing):
    volume = tmp_path / "mounted"
    root = volume / "archive"
    seen = []

    def usage(path):
        seen.append(path)
        if missing and path == root:
            raise FileNotFoundError(path)
        return SimpleNamespace(free=123 if path in (root, volume) else 0)

    monkeypatch.setattr(client.shutil, "disk_usage", usage)
    assert client._disk_free(root) == 123
    assert seen == ([root, volume] if missing else [root])


@pytest.mark.parametrize(
    ("platform", "description"),
    [("win32", "DPAPI + 受保护 DACL（当前用户）"), ("darwin", "非同步 Keychain（当前用户）")],
)
def test_vault_description(monkeypatch, platform, description):
    monkeypatch.setattr(sys, "platform", platform)
    assert client.vault_description() == description


def test_linux_rejected(monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    with pytest.raises(NotImplementedError, match="linux"):
        client.doctor()
