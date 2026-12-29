"""Locate only explicitly supplied root-relative files. Keep evidence server-side."""

import os
import stat
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

import pywintypes
import win32con
import win32file

from kilidown.adapters.postprocess import fingerprint
from kilidown.core.integrity import _stamp
from kilidown.core.template import root_for, within
from kilidown.domain import Failure, digest, require


@dataclass(frozen=True)
class Location:
    asset_id: str
    archive_id: str
    root: Path
    revision: str
    status: str
    matches: tuple[tuple[str, str], ...]

    def public(self):
        return {
            "asset_id": self.asset_id,
            "archive_id": self.archive_id,
            "status": self.status,
            "candidates": [name for name, _ in self.matches],
        }


def authorized_root(row):
    root = root_for(row["root_id"])
    require(root.drive.upper() != "C:", "PATH_INVALID")
    within(root, Path(row["abs_path"]))
    return root


def candidate_path(root, name):
    require(isinstance(name, (str, Path)) and name, "PATH_INVALID")
    relative = Path(name)
    require(
        relative.parts
        and not relative.anchor
        and ".." not in relative.parts
        and relative.parts[0].casefold() != ".kilidown-tmp"
        and not os.path.isreserved(relative),
        "PATH_INVALID",
    )
    return within(root, root / relative)


@contextmanager
def locked_match(path, row):
    """Yield a stable full-hash match and deny writes/deletes until the caller exits."""
    try:
        info = path.lstat()
    except FileNotFoundError:
        yield None
        return
    require(stat.S_ISREG(info.st_mode), "PATH_INVALID")
    if info.st_size != row["bytes"]:
        yield None
        return
    try:
        handle = win32file.CreateFile(
            str(path),
            win32con.GENERIC_READ,
            win32con.FILE_SHARE_READ,
            None,
            win32con.OPEN_EXISTING,
            win32file.FILE_FLAG_OPEN_REPARSE_POINT,
            None,
        )
    except pywintypes.error as exc:
        raise Failure("CONFLICT", "File unavailable") from exc
    try:
        before = _stamp(path, handle, row, False)
        matches = fingerprint(path) == row["sha256"]
        require(before == _stamp(path, handle, row, False), "CONFLICT")
        yield (before, handle) if matches else None
    finally:
        handle.Close()


def locate(store, asset_id, candidates):
    require(isinstance(candidates, (list, tuple)))
    row = store.one("SELECT * FROM downloaded_assets WHERE asset_id=?", (asset_id,))
    require(row, "NOT_FOUND")
    root = authorized_root(row)
    original = Path(row["abs_path"])
    paths = dict.fromkeys(candidate_path(root, name) for name in candidates)
    matches = []
    for path in paths:
        if path == original:
            continue
        with locked_match(path, row) as match:
            if match:
                matches.append((path.relative_to(root).as_posix(), match[0]))
    with locked_match(original, row) as existing:
        if existing:
            status = "copy" if matches else "present"
        elif original.exists():
            status = "conflict"
        elif not matches:
            status = "no_match"
        else:
            status = "multiple" if len(matches) > 1 else "matched"
    return Location(asset_id, row["archive_id"], root, digest(row), status, tuple(matches))
