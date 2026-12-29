"""Standalone credential boundary checks. All secrets are synthetic."""

import logging
import os
import subprocess
import sys
import time
from contextlib import nullcontext
from unittest.mock import Mock

import pytest

from kilidown.adapters import auth, downloaders
from kilidown.adapters.auth import Vault, keychain
from kilidown.domain import Failure

MARKER = "SYNTH_SESSDATA_M4"


def test_darwin_import_without_win32():
    script = """
import sys
for name in ("pywintypes", "win32api", "win32file", "win32con", "win32crypt", "win32security"):
    sys.modules[name] = None
sys.platform = "darwin"
from kilidown.adapters.auth import Vault, keychain
from kilidown.adapters.downloaders import yutto_cli, yt_dlp_cli
assert isinstance(Vault().keychain, keychain.Keychain)
"""
    subprocess.run([sys.executable, "-B", "-I", "-c", script], check=True, timeout=10)


def test_linux_rejected(monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    with pytest.raises(Failure, match="linux"):
        Vault()
    with pytest.raises(Failure, match="macOS"):
        keychain.Keychain()


@pytest.fixture
def sandbox(tmp_path, monkeypatch):
    root = tmp_path / "m4"
    root.mkdir()
    monkeypatch.setenv("KILIDOWN_HOME", str(root))
    return root


@pytest.fixture
def mac(monkeypatch, sandbox):
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(auth, "FileLock", nullcontext)
    backend = Mock()
    backend.read.return_value = None
    monkeypatch.setattr(keychain, "_Security", lambda: backend)
    return backend


def test_keychain_refusal_no_fallback(mac, sandbox):
    vault = Vault()
    mac.write.side_effect = PermissionError(MARKER)
    with pytest.raises(Failure, match="解锁.*重新扫码") as denied:
        vault.save({"cookies": {"SESSDATA": MARKER}}, "guest")
    assert MARKER not in str(denied.value)
    mac.read.side_effect = PermissionError(MARKER)
    with pytest.raises(Failure, match="解锁.*重新扫码") as locked:
        vault.session()
    assert MARKER not in str(locked.value)
    assert not list(sandbox.iterdir())


def test_keychain_account_rotation(mac):
    vault = Vault()
    mac.write.side_effect = lambda data: setattr(mac.read, "return_value", data)
    vault.save({"cookies": {"SESSDATA": MARKER}}, "guest")
    first = vault.session()["generation"]
    vault.save({"cookies": {"SESSDATA": MARKER + "_OTHER"}}, first)
    second = vault.session()["generation"]
    assert second != first and vault.status()["authenticated"]
    vault.logout()
    assert vault.session()["generation"] not in ("guest", first, second)
    assert vault.session()["cookies"] == {}
    for stale in (first, second):
        with pytest.raises(Failure, match="Login state changed"):
            vault.save({"cookies": {"SESSDATA": MARKER}}, stale)


@pytest.mark.parametrize("engine", downloaders.ENGINES)
def test_block_before_launch(engine, sandbox, monkeypatch):
    monkeypatch.setattr(downloaders, "run_tree", lambda *args: pytest.fail("engine launched"))
    monkeypatch.setattr(downloaders, "binary", lambda name: pytest.fail("engine resolved"))
    vault = Vault()
    adapter = downloaders.ENGINES[engine](vault, None)
    with pytest.raises(Failure) as err:
        adapter.execute(None, sandbox, "archive_4k", {"SESSDATA": MARKER}, None)
    assert err.value.code == "LOGIN_MEMORY_HANDOFF_UNSUPPORTED"
    assert MARKER not in str(err.value.data())
    with vault.credentials(engine, {"SESSDATA": MARKER}) as access:
        with pytest.raises(Failure) as rejected:
            adapter.argv(None, sandbox, "archive_1080p", access)
        assert rejected.value.code == "LOGIN_MEMORY_HANDOFF_UNSUPPORTED"
    with pytest.raises(Failure, match="VAULT"):
        adapter.argv(None, sandbox, "archive_1080p", sandbox / "cookie.txt")
    assert not list(sandbox.rglob("*.*"))


@pytest.mark.parametrize("engine", downloaders.ENGINES)
def test_kill_during_access(engine, sandbox):
    script = """
import sys, time
from pathlib import Path
from kilidown.adapters.auth import Vault
vault = Vault()
with vault.credentials(sys.argv[1], {"SESSDATA": sys.stdin.readline().strip()}) as access:
    assert access.authenticated
    Path("ready").touch()
    time.sleep(30)
"""
    env = os.environ.copy()
    for name in ("KILIDOWN_HOME", "TEMP", "TMP", "TMPDIR", "APPDATA", "LOCALAPPDATA"):
        env[name] = str(sandbox)
    with subprocess.Popen(
        [sys.executable, "-B", "-I", "-c", script, engine],
        cwd=sandbox,
        env=env,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    ) as child:
        try:
            child.stdin.write(MARKER.encode() + b"\n")
            child.stdin.flush()
            deadline = time.monotonic() + 10
            while not (sandbox / "ready").exists():
                assert child.poll() is None and time.monotonic() < deadline
                time.sleep(0.02)
        finally:
            child.kill()
            stdout, stderr = child.communicate(timeout=5)
    assert MARKER.encode() not in stdout + stderr
    assert [p.name for p in sandbox.rglob("*") if p.is_file()] == ["ready"]


def test_log_filter(caplog):
    old = logging.getLogRecordFactory()
    try:
        auth.secure_logs()
        logging.getLogger(__name__).warning("Cookie: SESSDATA=%s", MARKER)
        assert "[redacted]" in caplog.text and MARKER not in caplog.text
    finally:
        logging.setLogRecordFactory(old)
