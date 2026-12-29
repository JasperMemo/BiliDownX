import os
import re
import stat
import string
import tomllib
from pathlib import Path

import win32con
import win32file

from kilidown.domain import Failure, Media, require


def home():
    return Path(os.environ.get("KILIDOWN_HOME", Path.home() / ".kilidown")).absolute()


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


def root_for(root_id="default"):
    cfg = home() / "config.toml"
    roots = {"default": str(Path.home() / "Videos" / "Kilidown")}
    if cfg.exists():
        try:
            roots.update(tomllib.loads(within(home(), cfg).read_text("utf-8-sig")).get("roots", {}))
        except ValueError, TypeError:
            raise Failure("PATH_INVALID") from None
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


def render(root, template, media: Media, preset):
    fields = {
        "title": media.title,
        "uploader": media.uploader,
        "year": media.pubdate[:4],
        "pubdate": media.pubdate,
        "bvid": media.bvid,
        "cid": media.cid,
        "p_index": f"{media.p_index:02}",
        "preset": preset,
    }
    parts = template.split("/")
    require(1 <= len(parts) <= 6, "PATH_INVALID")
    out = root
    identity = f"_[{media.bvid}]_P{media.p_index:02}_{media.cid}_{preset}"
    for i, part in enumerate(parts):
        require(
            part and part == part.rstrip(". ") and not re.search(BAD, part) and part != ".kilidown-tmp",
            "PATH_INVALID",
        )
        try:
            for literal, key, fmt, conv in string.Formatter().parse(part):
                require(key is None or (key in fields and not fmt and not conv), "PATH_INVALID")
            text = part.format_map({k: clean(v) for k, v in fields.items()})
        except KeyError, ValueError, IndexError:
            raise Failure("PATH_INVALID") from None
        require(
            text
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
