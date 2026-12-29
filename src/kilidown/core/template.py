import os
import re
import stat
import string
import tomllib
from datetime import date
from functools import lru_cache
from pathlib import Path

import win32con
import win32file

from kilidown.domain import Failure, Media, require


@lru_cache(maxsize=8)
def _find_workspace(start: Path):
    for root in [start, *start.parents]:
        cfg = root / "pyproject.toml"
        if cfg.is_file():
            try:
                if (
                    tomllib.loads(cfg.read_text("utf-8-sig")).get("project", {}).get("name")
                    == "kilidown"
                ):
                    return root
            except OSError, ValueError, AttributeError:
                continue
    return None


def workspace():
    return _find_workspace(Path(__file__).resolve().parent) or _find_workspace(Path.cwd())


def home():
    explicit = os.environ.get("KILIDOWN_HOME")
    if explicit:
        return Path(explicit).expanduser().absolute()
    return (workspace() or Path.cwd()) / ".kilidown"


def local_environment():
    """Private process temp and user caches for the worker and transfer tools."""
    temp = within(home(), home() / "tmp")
    temp.mkdir(parents=True, exist_ok=True)
    return {
        name: str(temp)
        for name in (
            "TMPDIR",
            "TEMP",
            "TMP",
            "APPDATA",
            "LOCALAPPDATA",
            "XDG_CACHE_HOME",
            "XDG_CONFIG_HOME",
            "HOME",
            "USERPROFILE",
        )
    } | {"PYTHONDONTWRITEBYTECODE": "1"}


def within(root: Path, p: Path):
    root = root.absolute()
    p = p.absolute()
    require(
        p.is_relative_to(root)
        and ".." not in p.parts
        and root.drive
        and not root.drive.startswith("\\\\"),
        "PATH_INVALID",
    )
    for f in [p, *p.parents]:
        try:
            st = f.lstat()
        except FileNotFoundError:
            continue
        require(
            not (getattr(st, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)
            and not (stat.S_ISREG(st.st_mode) and st.st_nlink > 1),
            "PATH_INVALID",
        )
    require(p.resolve().is_relative_to(root.resolve()), "PATH_INVALID")
    return p


def configured_roots():
    cfg = home() / "config.toml"
    roots = {"default": str((workspace() or home().parent) / ".kilidown-output")}
    if cfg.exists():
        try:
            configured = tomllib.loads(within(home(), cfg).read_text("utf-8-sig")).get("roots", {})
            require(isinstance(configured, dict), "PATH_INVALID")
            roots.update(configured)
        except ValueError, TypeError:
            raise Failure("PATH_INVALID") from None
    return roots


def root_for(root_id="default"):
    roots = configured_roots()
    require(root_id in roots and isinstance(roots[root_id], str), "PATH_INVALID")
    root = Path(roots[root_id]).expanduser()
    require(
        root.is_absolute()
        and len(root.parts) > 1
        and ".." not in root.parts
        and not home().is_relative_to(root),
        "PATH_INVALID",
    )
    require(
        win32file.GetDriveType(root.anchor) == win32con.DRIVE_FIXED,
        "PATH_INVALID",
        "Use a local fixed drive",
    )
    return within(root, root)


def units(s):
    return len(s.encode("utf-16-le")) // 2


def clip(s, n):
    return s.encode("utf-16-le")[: n * 2].decode("utf-16-le", "ignore").rstrip(" .")


BAD = r'[<>:"/\\|?*\x00-\x1f]'
DEVICE = r"(?i)(?:CON|AUX|PRN|NUL|COM[1-9¹²³]|LPT[1-9¹²³])(?:\..*)?"


def clean(value):
    s = re.sub(BAD, "_", str(value)).strip(" .") or "_"
    return "_" + s if re.fullmatch(DEVICE, s) else s


def _segment(part, fields, media):
    pieces = []
    for literal, key, fmt, conv in string.Formatter().parse(part):
        pieces.append(literal)
        if key is None:
            continue
        require(key in fields and not conv, "PATH_INVALID")
        if not fmt:
            text = fields[key]
        elif key == "pubdate":
            require(re.fullmatch(r"(?:%[Yymd]|[-_. ]){1,24}", fmt), "PATH_INVALID")
            text = date.fromisoformat(media.pubdate).strftime(fmt)
        elif key == "p_index":
            require(re.fullmatch(r"0?[1-6]d", fmt), "PATH_INVALID")
            text = format(media.p_index, fmt)
        else:
            raise Failure("PATH_INVALID")
        pieces.append(clean(text))
    return "".join(pieces)


def render(root, template, media: Media, preset, *, probe=None, base=None):
    probe = probe or {}

    fields = {
        "title": media.title,
        "uploader": media.uploader,
        "year": media.pubdate[:4],
        "pubdate": media.pubdate,
        "bvid": media.bvid,
        "cid": media.cid,
        "p_index": f"{media.p_index:02}",
        "preset": preset,
        "uploader_mid": media.uploader_mid,
        "p_title": media.p_title,
        "category": media.category,
        "collection": media.collection,
        "quality": f"{probe['height']}p" if probe.get("height") else "unknown",
        "codec": probe.get("video_codec") or probe.get("audio_codec") or "unknown",
    }
    parts = template.split("/")
    require(1 <= len(parts) <= 6, "PATH_INVALID")
    out = root
    identity = f"_[{media.bvid}]_P{media.p_index:02}_{media.cid}_{base or preset}"
    for i, part in enumerate(parts):
        require(part and part == part.rstrip(". "), "PATH_INVALID")
        try:
            text = _segment(part, fields, media)
        except KeyError, ValueError, IndexError:
            raise Failure("PATH_INVALID") from None
        require(
            text
            and not re.search(BAD, text)
            and text == text.rstrip(" .")
            and not re.fullmatch(DEVICE, text)
            and text.lower() != ".kilidown-tmp",
            "PATH_INVALID",
        )
        remaining = len(parts) - i - 1
        suffix = identity if not remaining else ""
        # Reserve an identity suffix and room for every remaining path component.
        budget = min(150 - units(suffix), 205 - units(str(out)) - 1 - units(identity) - remaining * 5)
        require(budget > 0, "PATH_INVALID")
        segment = (clip(text, budget) or "_") + suffix
        require(not re.fullmatch(DEVICE, segment) and segment.lower() != ".kilidown-tmp", "PATH_INVALID")
        out = out / segment
    return within(root, out)
