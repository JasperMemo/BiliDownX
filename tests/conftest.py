import json
import os
import tempfile
from pathlib import Path

import pytest

# Bootstrap before the first fixture, including session-scoped tooling and captures.
PROJECT = Path(__file__).resolve().parents[1]
TEMP_VARS = ("TEMP", "TMP", "TMPDIR", "LOCALAPPDATA", "APPDATA", "XDG_CACHE_HOME")
SESSION_TEMP = PROJECT / ".kilidown-tmp" / "test-session"
SESSION_TEMP.mkdir(parents=True, exist_ok=True)
for name in TEMP_VARS:
    os.environ[name] = str(SESSION_TEMP)
tempfile.tempdir = str(SESSION_TEMP)


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    sandbox = tmp_path / "tmp"
    sandbox.mkdir()
    for name in TEMP_VARS:
        monkeypatch.setenv(name, str(sandbox))
    monkeypatch.setattr(tempfile, "tempdir", str(sandbox))
    path = tmp_path / "home"
    path.mkdir()
    monkeypatch.setenv("KILIDOWN_HOME", str(path))
    (path / "config.toml").write_text(
        "[roots]\ndefault=" + json.dumps(str(tmp_path / "archive")) + "\n", encoding="utf8"
    )


@pytest.fixture
def store():
    from kilidown.adapters.storage.sqlite_store import Store

    return Store()


@pytest.fixture
def vault():
    from kilidown.adapters.auth import Vault

    return Vault()


@pytest.fixture
def client(store, vault, monkeypatch):
    from kilidown.core.client import Client

    monkeypatch.setattr("kilidown.core.client.ensure_worker", lambda: "starting")
    return Client(store, vault)


@pytest.fixture
def media():
    from kilidown.domain import Media

    return Media(
        "BV1xx411c7mD", 1337, 2, "Test & <Mock>", "UP", "2026-12-12", 1, "https://i0.hdslb.com/pic.jpg"
    )
