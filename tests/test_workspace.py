"""The project checkout owns both runtime and test defaults."""

import json
import os
import tempfile
from pathlib import Path

from kilidown.core.template import home, local_environment, root_for, workspace

REPO = Path(__file__).resolve().parents[1]


def test_project_defaults(monkeypatch, tmp_path):
    monkeypatch.delenv("KILIDOWN_HOME")
    monkeypatch.chdir(tmp_path)
    assert workspace() == REPO
    assert home() == REPO / ".kilidown"
    assert root_for() == REPO / ".kilidown-output"
    assert not home().is_relative_to(root_for())
    assert home().drive.upper() != "C:" and root_for().drive.upper() != "C:"


def test_explicit_roots_win(tmp_path, monkeypatch):
    custom = tmp_path / "custom"
    custom.mkdir()
    monkeypatch.setenv("KILIDOWN_HOME", str(custom))
    assert home() == custom
    default = tmp_path / "media"
    (custom / "config.toml").write_text("[roots]\ndefault=" + json.dumps(str(default)), encoding="utf8")
    assert root_for() == default


def test_temporary_files_are_local(tmp_path, tmp_path_factory):
    assert tmp_path_factory.getbasetemp() == REPO / ".kilidown-tmp" / "pytest"
    assert tmp_path.resolve().is_relative_to(REPO)
    assert Path(tempfile.gettempdir()) == tmp_path / "tmp"
    for key in ("TEMP", "TMP", "TMPDIR", "LOCALAPPDATA", "APPDATA"):
        assert Path(os.environ[key]) == tmp_path / "tmp"
        assert Path(local_environment()[key]).is_relative_to(home())
    with tempfile.NamedTemporaryFile() as f:
        assert Path(f.name).resolve().is_relative_to(tmp_path)
