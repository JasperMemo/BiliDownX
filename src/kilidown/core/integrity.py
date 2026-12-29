"""Read-only archive checks with a separate, expendable cache of successful observations."""

import hashlib
import json
import os
import stat
import sys
import time
from pathlib import Path

from kilidown.adapters.postprocess import file_state, open_read
from kilidown.core.template import root_for, within
from kilidown.domain import Failure, digest, require


def check_stream(path, row):
    """Check the actual file against the saved probe, independent of today's preset."""
    from kilidown.adapters.downloaders import probe

    expected = json.loads(row["probe"])
    video = row["kind"] == "video"
    if video:
        preset = "archive_4k" if row["format"] == "mkv" else "archive_1080p"
    else:
        preset = "audio_podcast"
    codec = expected.get("audio_codec") or ("aac" if row["format"] == "m4a" else row["format"])
    actual = probe(path, preset, expected.get("duration_sec") or 0, audio_codec=codec, deep=True)
    require(actual["container"] == row["format"], "VERIFY")
    for field in ("video_codec", "audio_codec", "width", "height"):
        if expected.get(field) is not None:
            require(actual[field] == expected[field], "VERIFY")


def _change_time(handle):
    # FILE_BASIC_INFO.ChangeTime in 100 ns ticks. Conversion to datetime loses precision.
    import ctypes

    info = (ctypes.c_int64 * 5)()
    get_info = ctypes.WinDLL("kernel32", use_last_error=True).GetFileInformationByHandleEx
    if not get_info(ctypes.c_void_p(int(handle)), 0, ctypes.byref(info), ctypes.sizeof(info)):
        raise ctypes.WinError(ctypes.get_last_error())
    return info[3]


def _stamp(path, handle, row, deep, *, state=None):
    if state is None:
        state = file_state(path.lstat())
    if sys.platform == "win32":
        # Relocation also calls this with a locked native handle.
        change = _change_time(handle)
    elif sys.platform == "darwin":
        change = state[-1]
    else:
        raise Failure("PATH_INVALID")
    return digest(
        [
            str(path),
            state,
            change,
            row["sha256"],
            row["bytes"],
            row["kind"],
            row["format"],
            row["probe"] if deep else None,
        ]
    )


def inspect_file(row, cached, deep, report):
    root = root_for(row["root_id"])
    path = within(root, Path(row["abs_path"]))
    info = path.lstat()
    require(stat.S_ISREG(info.st_mode), "NOT_FILE")
    require(info.st_size > 0, "EMPTY")
    require(info.st_size == row["bytes"], "SIZE_MISMATCH")
    require(row["sha256"], "HASH_MISSING")
    initial = file_state(info)
    with open(path, "rb", opener=open_read) as stream:
        fd = stream.fileno()
        handle = fd
        if sys.platform == "win32":
            import msvcrt

            handle = msvcrt.get_osfhandle(fd)

        def snapshot():
            require(
                initial == file_state(os.fstat(fd)) == file_state(within(root, path).lstat()),
                "CHANGED_DURING_SCAN",
            )
            return _stamp(path, handle, row, deep, state=initial)

        before = snapshot()
        if before == cached:
            require(before == snapshot(), "CHANGED_DURING_SCAN")
            report["reused"] += 1
            return before

        report["hashed"] += 1
        actual = hashlib.file_digest(stream, "sha256").hexdigest()
        require(before == snapshot(), "CHANGED_DURING_SCAN")
        require(actual == row["sha256"], "HASH_MISMATCH")
        if deep:
            report["probed"] += 1
            try:
                check_stream(path, row)
            except (Failure, KeyError, ValueError, TypeError, AttributeError) as e:
                raise Failure("STREAM_INVALID") from e
            require(before == snapshot(), "CHANGED_DURING_SCAN")
        return before


def verify_library(store, ref=None, *, deep=False, incremental=False):
    clause = ""
    args = ()
    if ref is not None:
        require(bool(ref))
        clause = " WHERE " + ("bvid" if ref.startswith("BV") else "archive_id") + "=?"
        args = (ref,)
    rows = store.rows("SELECT * FROM downloaded_assets" + clause + " ORDER BY asset_id", args)
    require(ref is None or rows, "NOT_FOUND")
    report = {
        "valid": True,
        "checked": len(rows),
        "hashed": 0,
        "probed": 0,
        "reused": 0,
        "incremental": incremental,
        "deep": deep,
        "invalid_asset_ids": [],
        "diagnostics": [],
    }
    now = time.time()
    previous = {}
    if incremental:
        previous = {
            r["name"]: r["value"]
            for r in store.rows(
                "SELECT name,value FROM cache WHERE name LIKE 'verify:%' AND expiry BETWEEN ? AND ?",
                (now, now + 86400),
            )
        }
    # No durable transaction is held across a filesystem read or process launch.
    for start in range(0, len(rows), 64):
        writes = []
        failures = []
        for row in rows[start : start + 64]:
            media = deep and row["kind"] in ("audio", "video")
            aid = row["asset_id"]
            key = f"verify:{aid}:{int(media)}"
            try:
                stamp = inspect_file(row, previous.get(key), media, report)
                if previous.get(key) != stamp:
                    writes.append((key, stamp, now + 86400))
                continue
            except FileNotFoundError:
                reason = "MISSING"
            except OSError:
                reason = "IO_ERROR"
            except Failure as exc:
                reason = exc.code
            report["valid"] = False
            report["invalid_asset_ids"].append(aid)
            report["diagnostics"].append(
                {"asset_id": aid, "archive_id": row["archive_id"], "kind": row["kind"], "reason": reason}
            )
            failures.extend([(f"verify:{aid}:0",), (f"verify:{aid}:1",)])
        if writes or failures:
            with store.tx() as db:
                db.executemany("DELETE FROM cache WHERE name=?", failures)
                db.executemany("INSERT OR REPLACE INTO cache(name,value,expiry) VALUES(?,?,?)", writes)
    return report
