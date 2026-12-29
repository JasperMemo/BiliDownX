"""Standalone M1 checks. macOS 真机行为待原生 runner 复验。"""

import stat
import subprocess
import sys
from pathlib import Path, PurePosixPath
from types import SimpleNamespace

import pytest

from kilidown.core.batch import MAX_FILE, load_manifest, parse_manifest
from kilidown.core.template import clean, within
from kilidown.domain import Failure
from kilidown.ports import volumes


def test_import_without_pywin32():
    subprocess.run(
        [
            sys.executable,
            "-c",
            """
import sys
sys.platform = 'darwin'
for module in ('pywintypes', 'win32con', 'win32file', 'win32api', 'win32job'):
    sys.modules[module] = None
from kilidown.core import template, batch
assert batch.parse_manifest(b'["AV1"]', 'json').items == ['AV1']
""",
        ],
        check=True,
    )


@pytest.fixture
def apfs(monkeypatch):
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(volumes, "_mac_volume", lambda path: (b"apfs", True))


@pytest.mark.parametrize("volume", [(b"apfs", False), (b"hfs", True), (b"smbfs", False)])
def test_reject_other_volumes(apfs, tmp_path, monkeypatch, volume):
    monkeypatch.setattr(volumes, "_mac_volume", lambda path: volume)
    with pytest.raises(Failure, match="Local APFS"):
        within(tmp_path, tmp_path / "new" / "child")


def test_authorized_directory(apfs, tmp_path):
    root = tmp_path / "selected"
    assert within(root, root / "new") == root / "new"
    for path in (root.parent / "outside", root / ".." / "outside"):
        with pytest.raises(Failure, match="PATH_INVALID"):
            within(root, path)


@pytest.mark.parametrize("redirect", ["selected", "selected/sub"])
def test_recheck_link_after_validation(apfs, tmp_path, monkeypatch, redirect):
    root = tmp_path / "selected"
    sub = root / "sub"
    sub.mkdir(parents=True)
    target = sub / "list.json"
    target.write_bytes(b'["AV1"]')
    assert load_manifest(target).items == ["AV1"]
    original = Path.lstat

    def redirected(path):
        if path == tmp_path / redirect:
            return SimpleNamespace(st_mode=stat.S_IFLNK)
        return original(path)

    monkeypatch.setattr(Path, "lstat", redirected)
    with pytest.raises(Failure, match="PATH_INVALID"):
        within(root, target)
    with pytest.raises(Failure, match="PATH_INVALID"):
        load_manifest(target)


def test_nested_mount(apfs, tmp_path, monkeypatch):
    nested = tmp_path / "mounted"
    nested.mkdir()
    original = Path.lstat

    def mounted(path):
        info = original(path)
        if path == nested:
            return SimpleNamespace(st_mode=info.st_mode, st_dev=info.st_dev + 1)
        return info

    monkeypatch.setattr(Path, "lstat", mounted)
    with pytest.raises(Failure, match="PATH_INVALID"):
        within(tmp_path, nested / "file")


@pytest.mark.parametrize("other", ["Cafe\u0301", "CAFÉ", "cafe\u0301"])
def test_ambiguous_name(apfs, tmp_path, other):
    existing = tmp_path / "Café"
    existing.mkdir()
    assert within(tmp_path, existing) == existing
    with pytest.raises(Failure, match="Ambiguous"):
        within(tmp_path, tmp_path / other / "new")


@pytest.mark.parametrize("device", ["CON", "lpt¹.txt", "NUL .json", "CONOUT$.json"])
def test_reserved_names(apfs, tmp_path, device):
    assert clean(device) == "_" + device
    with pytest.raises(Failure, match="PATH_INVALID"):
        within(tmp_path, tmp_path / device)


def test_manifest_boundary(apfs, tmp_path):
    file = tmp_path / "input.json"
    file.write_bytes(b'["AV1"]')
    alias = tmp_path / "alias.json"
    alias.hardlink_to(file)
    for path in (file, alias, tmp_path / "stream:data.json", tmp_path / "input.toml"):
        with pytest.raises(Failure, match="PATH_INVALID"):
            load_manifest(path)
    alias.unlink()
    file.write_bytes(b" " * (MAX_FILE + 1))
    with pytest.raises(Failure, match="2 MiB"):
        load_manifest(file)


@pytest.mark.parametrize(
    ("blob", "fmt"),
    [(b'{"items":[],"items":["AV1"]}', "json"), (b"items: [&x AV1, *x]", "yaml")],
)
def test_restricted_manifest(blob, fmt):
    with pytest.raises(Failure):
        parse_manifest(blob, fmt)


def test_linux_unsupported(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    with pytest.raises(Failure, match="Unsupported platform: linux"):
        within(tmp_path, tmp_path)
    with pytest.raises(Failure, match="Unsupported platform: linux"):
        load_manifest(tmp_path / "input.json")


def test_unmounted_external_volume(monkeypatch):
    root = PurePosixPath("/Volumes/Archive/media")
    monkeypatch.setattr(Path, "is_mount", lambda path: False)
    with pytest.raises(Failure, match="PATH_INVALID"):
        volumes._check_mac_mount(root)
    monkeypatch.setattr(Path, "is_mount", lambda path: path.name == "Archive")
    volumes._check_mac_mount(root)
