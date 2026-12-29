"""Read-only archive checks with a separate, expendable cache of successful observations."""

import json
import stat
import time
from pathlib import Path

import pywintypes
import win32con
import win32file

from kilidown.adapters.downloaders import probe
from kilidown.adapters.postprocess import fingerprint
from kilidown.core.template import root_for, within
from kilidown.domain import Failure, digest, require


def check_stream(path, row):
    """Check the actual file against the saved probe, independent of today's preset."""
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


def _stamp(path, handle, row, deep):
    st = path.lstat()
    require(
        stat.S_ISREG(st.st_mode)
        and st.st_nlink == 1
        and not st.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT,
        "PATH_INVALID",
    )
    # On Windows st_ctime historically means creation time. ChangeTime also catches
    # edits that preserve size and restore mtime. Include file ID and the ledger hash.
    change = win32file.GetFileInformationByHandleEx(handle, win32file.FileBasicInfo)["ChangeTime"]
    return digest(
        [
            str(path),
            st.st_dev,
            st.st_ino,
            st.st_size,
            st.st_mtime_ns,
            change.isoformat(),
            row["sha256"],
            row["bytes"],
            row["kind"],
            row["format"],
            row["probe"] if deep else None,
        ]
    )


def inspect_file(row, cached, deep, report):
    path = within(root_for(row["root_id"]), Path(row["abs_path"]))
    info = path.lstat()
    require(stat.S_ISREG(info.st_mode), "NOT_FILE")
    require(info.st_size > 0, "EMPTY")
    require(info.st_size == row["bytes"], "SIZE_MISMATCH")
    require(row["sha256"], "HASH_MISSING")
    # Deny concurrent writes and renames for the entire read (including FFprobe).
    handle = win32file.CreateFile(
        str(path),
        win32con.GENERIC_READ,
        win32con.FILE_SHARE_READ,
        None,
        win32con.OPEN_EXISTING,
        stat.FILE_ATTRIBUTE_NORMAL,
        None,
    )
    try:
        before = _stamp(path, handle, row, deep)
        if before == cached:
            report["reused"] += 1
            return before
        report["hashed"] += 1
        require(fingerprint(path) == row["sha256"], "HASH_MISMATCH")
        if deep:
            report["probed"] += 1
            try:
                check_stream(path, row)
            except (Failure, KeyError, ValueError, TypeError, AttributeError) as e:
                raise Failure("STREAM_INVALID") from e
        require(before == _stamp(path, handle, row, deep), "CHANGED_DURING_SCAN")
        return before
    finally:
        handle.Close()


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
            except OSError, pywintypes.error:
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
