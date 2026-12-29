"""Sidecars are derived independently of the media engine."""

import hashlib
import json
import os
import re
import stat
import sys
import time
import uuid
import xml.etree.ElementTree as ET
from dataclasses import asdict
from pathlib import Path

from defusedxml.common import DefusedXmlException
from defusedxml.ElementTree import fromstring
from PIL import Image, UnidentifiedImageError

from kilidown.core.template import root_for, units, within
from kilidown.domain import Failure, digest, require


def __getattr__(name):
    # Media tools load the platform process adapter. Storage and replay do not need it.
    if name in {
        "MediaSource",
        "MuxPlan",
        "inspect_media",
        "mux_args",
        "mux_media",
        "plan_mux",
        "convert_cover",
        "danmaku_ass",
        "parse_xml",
    }:
        from . import formats

        return getattr(formats, name)
    raise AttributeError(name)


def atomic(path, content):
    tmp = path.with_name(uuid.uuid4().hex + ".tmp")
    with tmp.open("xb") as f:
        f.write(content)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)
    return path


def open_read(path, flags):
    """File opener for hashing. Deny concurrent writes and deletion on Windows."""
    if sys.platform == "darwin":
        return os.open(path, flags | os.O_NOFOLLOW | os.O_NONBLOCK)
    require(sys.platform == "win32", "PATH_INVALID")
    import msvcrt

    import pywintypes
    import win32con
    import win32file

    try:
        handle = win32file.CreateFile(
            path,
            win32con.GENERIC_READ,
            win32con.FILE_SHARE_READ,
            None,
            win32con.OPEN_EXISTING,
            win32file.FILE_FLAG_OPEN_REPARSE_POINT,
            None,
        )
    except pywintypes.error as exc:
        raise OSError("Cannot lock file for reading") from exc
    fd = msvcrt.open_osfhandle(int(handle), flags)
    handle.Detach()  # Ownership transferred to the Python file object.
    return fd


def file_state(info):
    require(
        stat.S_ISREG(info.st_mode)
        and info.st_nlink == 1
        and not getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT,
        "PATH_INVALID",
    )
    require(info.st_ino != 0, "CHANGED_DURING_SCAN")
    # Windows lstat and fstat disagree on ctime after a rename. Compare birth time there.
    timestamp = info.st_birthtime_ns if sys.platform == "win32" else info.st_ctime_ns
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, timestamp


def fingerprint(path):
    with open(path, "rb", opener=open_read) as f:
        before = file_state(os.fstat(f.fileno()))
        require(before == file_state(path.lstat()), "CHANGED_DURING_SCAN")
        value = hashlib.file_digest(f, "sha256").hexdigest()
        require(
            before == file_state(os.fstat(f.fileno())) == file_state(path.lstat()),
            "CHANGED_DURING_SCAN",
        )
        return value


def verified(asset, full=True):
    try:
        p = within(root_for(asset["root_id"]), Path(asset["abs_path"]))
        return (
            p.is_file()
            and p.stat().st_size == asset["bytes"] > 0
            and (not full or fingerprint(p) == asset["sha256"])
        )
    except OSError:
        return False


def stamp(seconds):
    ms = round(float(seconds) * 1000)
    require(ms >= 0, "VERIFY")
    hours, ms = divmod(ms, 3600000)
    minutes, ms = divmod(ms, 60000)
    seconds, ms = divmod(ms, 1000)
    return f"{hours:02}:{minutes:02}:{seconds:02},{ms:03}"


def srt(lines):
    blocks = []
    for line in lines:
        text = str(line["content"]).strip().replace("\r", "")
        if text and line["to"] >= line["from"]:
            blocks.append(f"{len(blocks) + 1}\n{stamp(line['from'])} --> {stamp(line['to'])}\n{text}\n")
    require(blocks, "ASSET_UNAVAILABLE", "No subtitle text")
    return "\n".join(blocks).encode("utf-8")


def transcript(asset):
    require(asset["kind"] == "subtitle" and verified(asset), "NOT_FOUND")
    raw = Path(asset["abs_path"]).read_text("utf8")
    return "\n".join("\n".join(block.splitlines()[2:]) for block in raw.strip().split("\n\n"))


def metadata(media):
    obj = asdict(media)
    obj.pop("cover", None)
    return obj


class Sidecars:
    def __init__(self, client, tick):
        self.client = client
        self.tick = tick

    def produce(self, media, work, assets, missing, *, existing=None, dimensions=None):
        from .formats import convert_cover, danmaku_ass, parse_xml

        files, warnings = [], []
        existing = existing or {}
        raw_xml = None
        xml_failure = None

        def local(kind, formats):
            for fmt in formats:
                if source := existing.get((kind, fmt)):
                    p = within(root_for(source["root_id"]), Path(source["abs_path"]))
                    require(p.stat().st_size <= 32 * 1024**2, "VERIFY")
                    return p.read_bytes()
            return None

        def put(kind, ext, content, lang=""):
            path = within(work, work / (kind + ("-" + lang if lang else "") + "." + ext))
            require(content, "ASSET_UNAVAILABLE")
            files.append((kind, lang, atomic(path, content), {}))

        # XML is fetched once, archived independently, then used to derive ASS.
        for kind, ext in sorted(missing, key=lambda x: (x[0], x[1] == "ass")):
            self.tick("assets")
            try:
                if kind == "metadata_json":
                    put(kind, "json", json.dumps(metadata(media), ensure_ascii=False, indent=2).encode())
                elif kind == "nfo":
                    root = ET.Element("movie")
                    for tag, value in {
                        "title": media.title,
                        "studio": media.uploader,
                        "premiered": media.pubdate,
                        "uniqueid": media.bvid,
                        "runtime": str(round(media.duration_sec / 60)),
                    }.items():
                        ET.SubElement(root, tag).text = re.sub(
                            r"[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]", "", value
                        )
                    data = ET.tostring(root, encoding="utf-8", xml_declaration=True)
                    fromstring(data)
                    put(kind, "nfo", data)
                elif kind == "cover":
                    raw = local(kind, ("jpg", "webp"))
                    if raw is None:
                        require(media.cover, "ASSET_UNAVAILABLE")
                        raw = self.client.request(media.cover, binary=True)
                    put(kind, ext, convert_cover(raw, ext))
                elif kind == "danmaku":
                    if xml_failure:
                        raise xml_failure
                    if raw_xml is None:
                        raw_xml = local(kind, ("xml",))
                        if raw_xml is None:
                            raw_xml = self.client.request(
                                f"https://comment.bilibili.com/{media.cid}.xml", binary=True
                            )
                    parsed = parse_xml(raw_xml)
                    put(kind, ext, raw_xml if ext == "xml" else danmaku_ass(parsed, dimensions or {}))
                elif kind == "subtitle":
                    tracks = self.client.languages(media)
                    require(tracks, "ASSET_UNAVAILABLE", "No subtitle track")
                    ordered = sorted(
                        tracks,
                        key=lambda s: (
                            s.get("lan") not in ("zh-CN", "zh-Hans", "zh"),
                            s.get("lan", "").startswith("ai-"),
                        ),
                    )
                    track = ordered[0]
                    lang = track.get("lan") or "und"
                    require(re.fullmatch("[a-zA-Z0-9_-]{1,24}", lang), "VERIFY")
                    payload = self.client.request(track["subtitle_url"])
                    put(kind, "srt", srt(payload["body"]), lang)
            except Failure as e:
                if kind == "danmaku" and raw_xml is None:
                    xml_failure = e
                if e.retry_after_sec or e.code in {
                    "CANCELLED",
                    "CONFLICT",
                    "PATH_INVALID",
                    "AUTH_EXPIRED",
                }:
                    raise
                warnings.append({"kind": kind, "format": ext, "code": "ERR_" + e.code})
            except (
                ValueError,
                KeyError,
                TypeError,
                OverflowError,
                ET.ParseError,
                DefusedXmlException,
                UnidentifiedImageError,
                Image.DecompressionBombError,
            ):
                warnings.append({"kind": kind, "format": ext, "code": "ERR_VERIFY"})
        return files, warnings


def manifest(media, spec, archive_id, directory, files, warnings):
    root = root_for(spec["root_id"])
    entries = []
    for kind, lang, src, probe in files:
        src = within(root / ".kilidown-tmp", src)
        ext = src.suffix[1:]
        base = {
            "video": "media",
            "audio": "media",
            "nfo": "media",
            "metadata_json": "metadata",
            "cover": "poster",
            "subtitle": "media." + lang,
            "danmaku": "danmaku",
        }[kind]
        dst = within(root, directory / (base + "." + ext))
        require(units(str(dst)) <= 255, "PATH_INVALID")
        require(not dst.exists(), "ALREADY_EXISTS", "Unowned destination already exists")
        require(src.is_file() and src.stat().st_size > 0, "VERIFY")
        asset = {
            "asset_id": digest([archive_id, kind, lang, ext]),
            "archive_id": archive_id,
            "kind": kind,
            "lang": lang,
            "root_id": spec["root_id"],
            "abs_path": str(dst),
            "bytes": src.stat().st_size,
            "sha256": fingerprint(src),
            "format": ext,
            "bvid": media.bvid,
            "cid": media.cid,
            "title": media.title,
            "uploader": media.uploader,
            "preset": spec["preset"],
            "probe": json.dumps(probe),
            "created": time.time(),
        }
        entries.append({"source": str(src), "asset": asset})
    return {"entries": entries, "warnings": warnings}


def _publish_exclusive(src, dst):
    """One namespace operation so a crash never leaves two hard links to reconcile."""
    if sys.platform == "win32":
        src.rename(dst)
    elif sys.platform == "darwin":
        import ctypes

        # macOS 真机行为待原生 runner 复验。
        rename = ctypes.CDLL(None, use_errno=True).renamex_np
        rename.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint]
        rename.restype = ctypes.c_int
        if rename(os.fsencode(src), os.fsencode(dst), 0x00000004):  # RENAME_EXCL
            error = ctypes.get_errno()
            raise OSError(error, os.strerror(error))
    else:
        raise Failure("PATH_INVALID", f"Unsupported platform: {sys.platform}")


def commit(store, task, plan, inject=None):
    """Idempotent after a crash with a persisted 'publishing' intent. Exclusive on NTFS and APFS."""
    require(plan["entries"], "VERIFY")
    assets = []
    for step in plan["entries"]:
        store.tick(task, "publishing", committing=True)
        a = step["asset"]
        root = root_for(a["root_id"])
        src = within(root / ".kilidown-tmp", Path(step["source"]))
        dst = within(root, Path(a["abs_path"]))
        dst.parent.mkdir(parents=True, exist_ok=True)
        if src.exists():
            require(not dst.exists(), "ALREADY_EXISTS")
            before = file_state(src.lstat())
            require(before[2] == a["bytes"], "VERIFY")
            require(fingerprint(src) == a["sha256"], "VERIFY")
            # Hashing a large file can outlive the lease. Fence again immediately before publication.
            store.tick(task, "publishing", committing=True)
            try:
                within(root, src)
                within(root, dst)
                require(before == file_state(src.lstat()), "CHANGED_DURING_SCAN")
                _publish_exclusive(src, dst)
                require(file_state(dst.lstat())[:4] == before[:4], "CHANGED_DURING_SCAN")
            except FileExistsError:
                raise Failure("ALREADY_EXISTS") from None
        else:
            require(verified(a), "VERIFY", "Cannot reconcile published asset")
        assets.append(a)
        if inject:
            inject(len(assets))
    store.finish(task, "completed", assets=assets, warnings=plan["warnings"])
