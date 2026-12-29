"""Local filesystem boundaries for authorized output, state and manifest paths."""

import ntpath
import os
import stat
import sys
import unicodedata
from pathlib import Path, PureWindowsPath

from kilidown.domain import Failure, require


def _windows_volume(root: PureWindowsPath):
    require(len(root.drive) == 2 and root.drive.upper() != "C:", "PATH_INVALID")
    import win32api
    import win32con
    import win32file

    try:
        fixed = win32file.GetDriveType(root.anchor) == win32con.DRIVE_FIXED
        local_ntfs = fixed and win32api.GetVolumeInformation(root.anchor)[4] == "NTFS"
    except win32api.error:
        raise Failure("PATH_INVALID") from None
    require(
        local_ntfs,
        "PATH_INVALID",
        "Local fixed NTFS outside C: required",
    )


def _mac_volume(path: Path) -> tuple[bytes, bool]:
    """Darwin 64-bit statfs (sys/mount.h). macOS 真机行为待原生 runner 复验。"""
    import ctypes as c

    class StatFS(c.Structure):
        _fields_ = [
            ("bsize", c.c_uint32),
            ("iosize", c.c_int32),
            ("counts", c.c_uint64 * 5),
            ("fsid", c.c_int32 * 2),
            ("owner", c.c_uint32),
            ("type", c.c_uint32),
            ("flags", c.c_uint32),
            ("subtype", c.c_uint32),
            ("fstypename", c.c_char * 16),
            ("mount_names", c.c_char * 2048),
            ("reserved", c.c_uint32 * 8),
        ]

    libc = c.CDLL(None, use_errno=True)
    statfs = getattr(libc, "statfs$INODE64", libc.statfs)
    statfs.argtypes = [c.c_char_p, c.POINTER(StatFS)]
    info = StatFS()
    if statfs(os.fsencode(path), c.byref(info)) != 0:
        raise OSError(c.get_errno(), "statfs failed")
    return info.fstypename, bool(info.flags & 0x1000)  # MNT_LOCAL


def name_key(name: str) -> str:
    return unicodedata.normalize("NFC", unicodedata.normalize("NFD", name).casefold())


def _check_mac_mount(root: Path):
    # An unplugged external volume must never become a new folder on the boot disk.
    if len(root.parts) > 1 and name_key(root.parts[1]) == "volumes":
        require(len(root.parts) >= 3 and Path(*root.parts[:3]).is_mount(), "PATH_INVALID")


def _check_spelling(path: Path):
    key = name_key(path.name)
    with os.scandir(path.parent) as entries:
        require(
            all(entry.name == path.name or name_key(entry.name) != key for entry in entries),
            "PATH_INVALID",
            "Ambiguous Unicode or case spelling",
        )


def within(root: Path, p: Path) -> Path:
    """Recheck each existing ancestor, including the authorized root, on every use."""
    if sys.platform not in {"win32", "darwin"}:
        raise Failure("PATH_INVALID", f"Unsupported platform: {sys.platform}")
    root = root.absolute()
    p = p.absolute()
    require(
        p.is_relative_to(root)
        and ".." not in p.parts
        and all(
            ":" not in part and "\\" not in part and not ntpath.isreserved(part) for part in p.parts[1:]
        ),
        "PATH_INVALID",
    )
    mac = sys.platform == "darwin"
    if not mac:
        _windows_volume(root)
    else:
        require(root != root.parent, "PATH_INVALID")

    try:
        if mac:
            _check_mac_mount(root)
        current = Path(p.anchor)
        device = None
        for part in p.parts[1:]:
            child = current / part
            if mac and child.is_relative_to(root):
                _check_spelling(child)
            try:
                info = child.lstat()
            except FileNotFoundError:
                break
            require(
                not stat.S_ISLNK(info.st_mode)
                and not (getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)
                and (
                    stat.S_ISDIR(info.st_mode)
                    or (
                        child == p
                        and child != root
                        and stat.S_ISREG(info.st_mode)
                        and info.st_nlink == 1
                    )
                ),
                "PATH_INVALID",
            )
            if child == root:
                device = info.st_dev
            elif device is not None:
                require(info.st_dev == device, "PATH_INVALID")
            current = child
        if mac:
            require(_mac_volume(current) == (b"apfs", True), "PATH_INVALID", "Local APFS required")
        require(p.resolve().is_relative_to(root.resolve()), "PATH_INVALID")
    except OSError, ValueError:
        raise Failure("PATH_INVALID") from None
    return p
