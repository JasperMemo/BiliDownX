"""The project checkout owns both runtime and test defaults."""

import json
import os
import sys
import tempfile
from pathlib import Path

import pytest

from kilidown.core.template import home, local_environment, root_for, within, workspace
from kilidown.domain import Failure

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


def test_redirected_output_root(tmp_path):
    root = root_for()
    outside = tmp_path / "outside"
    outside.mkdir()
    if sys.platform == "win32":
        import _winapi

        _winapi.CreateJunction(str(outside), str(root))
    else:
        root.symlink_to(outside, target_is_directory=True)
    try:
        with pytest.raises(Failure, match="PATH_INVALID"):
            root_for()
        with pytest.raises(Failure, match="PATH_INVALID"):
            within(root, root / "escape")
    finally:
        if root.is_symlink():
            root.unlink()
        else:
            root.rmdir()


def test_windows_volume_policy(monkeypatch):
    from pathlib import PureWindowsPath
    from types import SimpleNamespace

    from kilidown.ports.volumes import _windows_volume

    monkeypatch.setattr(sys, "platform", "win32")
    drive = SimpleNamespace(GetDriveType=lambda anchor: 4)
    monkeypatch.setitem(sys.modules, "win32file", drive)
    monkeypatch.setitem(sys.modules, "win32con", SimpleNamespace(DRIVE_FIXED=3))
    api = SimpleNamespace(GetVolumeInformation=lambda anchor: (None, None, None, None, "exFAT"))
    monkeypatch.setitem(sys.modules, "win32api", api)
    with pytest.raises(Failure):
        _windows_volume(PureWindowsPath("D:/remote"))
    drive.GetDriveType = lambda anchor: 3
    with pytest.raises(Failure):
        _windows_volume(PureWindowsPath("D:/exfat"))
    api.GetVolumeInformation = lambda anchor: (None, None, None, None, "NTFS")
    _windows_volume(PureWindowsPath("D:/selected"))
    for root in ("C:/blocked", "//server/share/output"):
        with pytest.raises(Failure):
            _windows_volume(PureWindowsPath(root))
