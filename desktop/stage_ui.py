"""Collect only production WebView resources into a replaceable build directory."""

import argparse
import hashlib
import json
import os
import re
from pathlib import Path, PureWindowsPath
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
STATIC = (
    "features/explore/navigation.mjs",
    "features/basket/basket.js",
    "features/relocate/relocate.js",
    "features/repair/repair.js",
    "features/tracks/tracks.mjs",
    "js/api.js",
    "js/app.js",
    "js/archive.js",
    "js/jobs.js",
    "js/model.js",
    "js/theme.js",
    "js/ui.js",
    "js/workspace.js",
    "styles/console.css",
    "art/coast.svg",
)
BRAND = re.compile(r"/assets/brand/([A-Za-z0-9_-]+\.(?:css|ico|svg|png))\b")
EXCLUDED = re.compile(
    r"(?:^|[./_-])(?:demo|mocks?|tests?|spec|fixtures?|src|data|user|private|node_modules)(?:[./_-]|$)",
    re.IGNORECASE,
)


def check_path(path):
    drive = PureWindowsPath(path).drive.lower()
    if drive == "c:" or drive.startswith("\\\\") or ".." in path.parts:
        raise ValueError(f"Unsafe path: {path}")
    for part in (*path.parents, path):
        if part.is_symlink() or part.is_junction():
            raise ValueError(f"Linked path: {part}")


def resources(root):
    web = root / "web"
    yield "index.html", web / "index.html"
    for item in STATIC:
        yield f"static/{item}", web / item
    features = web / "features"
    check_path(features)
    for directory, names, files in features.walk():
        names[:] = [
            name for name in sorted(names) if re.fullmatch(r"[\w-]+", name) and not EXCLUDED.search(name)
        ]
        for name in names:
            check_path(directory / name)
        if directory == features:
            continue
        for name in sorted(files):
            if re.fullmatch(r"[\w-]+\.(?:m?js|css|svg|png|webp)", name) and not EXCLUDED.search(name):
                source = directory / name
                relative = source.relative_to(web).as_posix()
                if relative not in STATIC:
                    yield "static/" + relative, source


def stage_ui(output, root=ROOT):
    check_path(Path(output))
    output = Path(output).absolute()
    check_path(output)
    output = output.resolve()
    check_path(output)
    if os.name == "nt":
        if not re.fullmatch(r"[A-BD-Z]:", output.drive, re.IGNORECASE):
            raise ValueError("Choose a local non-C drive")
        if Path(output.anchor).stat().st_dev == Path("C:/").stat().st_dev:
            raise ValueError("System volume alias")
    if output.exists() and any(output.iterdir()):
        manifest = output / "manifest.json"
        check_path(manifest)
        if not manifest.is_file():
            raise ValueError("Expected an empty or previously staged directory")
        previous = json.loads(manifest.read_text(encoding="utf-8"))
        if previous.get("version") != 1 or "index.html" not in previous.get("sha256", {}):
            raise ValueError("Unrecognized staging manifest")
        for item in output.rglob("*"):
            check_path(item)
            if item.is_file() and item != manifest:
                digest = previous["sha256"].get(item.relative_to(output).as_posix())
                if digest != hashlib.sha256(item.read_bytes()).hexdigest():
                    raise ValueError("Unexpected content in staging directory")
    files = dict(resources(root))
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output.parent) as temp:
        target = Path(temp) / "ui"
        hashes = {}
        queue = list(files)
        for item in queue:
            source = files[item]
            check_path(source)
            if not source.is_file() or source.stat().st_nlink != 1:
                raise ValueError(f"Invalid resource: {source}")
            data = source.read_bytes()
            if source.suffix in {".html", ".css", ".js", ".mjs"}:
                for name in BRAND.findall(data.decode("utf-8")):
                    ref = "assets/brand/" + name
                    if ref not in files and not EXCLUDED.search(name):
                        files[ref] = root / ref
                        queue.append(ref)
            dest = target / item
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(data)
            hashes[item] = hashlib.sha256(data).hexdigest()
        manifest = {"version": 1, "sha256": hashes}
        (target / "manifest.json").write_text(
            json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
        previous = Path(temp) / "previous"
        if output.exists():
            output.rename(previous)
        try:
            target.rename(output)
        except OSError:
            if previous.exists():
                previous.rename(output)
            raise
        return manifest


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / ".kilidown-tmp/desktop-ui")
    stage_ui(parser.parse_args().output)
