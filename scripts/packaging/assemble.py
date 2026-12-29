"""Inspect a staged directory and print a release plan. Never emit an unsigned archive."""

import argparse
import hashlib
import json
import os
import subprocess
import tomllib
from pathlib import Path

from kilidown.adapters.downloaders import tools
from kilidown.core.roles import Role, parse_role
from kilidown.domain import Failure

if __package__:
    from .sign import TARGETS, signing_plan
else:
    from sign import TARGETS, signing_plan

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]


def inspect_stage(stage, target, host, backend, assets, slot):
    directory = backend.parent
    missing = []
    for name in (host, backend, *assets):
        path = stage / name
        if not path.is_file() or not path.stat().st_size or path.resolve() != path:
            missing.append(f"missing or invalid host/frozen input: {name.as_posix()}")
        elif name in (host, backend):
            with path.open("rb") as stream:
                try:
                    tools._check_architecture(stream, target)
                except Failure:
                    missing.append(f"invalid native executable: {name.as_posix()}")
    lock = stage / directory / "tools.lock.json"
    if (
        not lock.is_file()
        or lock.resolve() != lock
        or lock.read_bytes() != (HERE / "tools.lock.json").read_bytes()
    ):
        missing.append("frozen tools.lock.json missing or mismatched")
    if slot["status"] != "verified":
        missing.append("tools.lock.json pending")
    for item in slot["files"].values():
        path = stage / directory / "tools" / target / item["name"]
        if not item["sha256"]:
            missing.append(f"missing SHA-256: {item['name']}")
        elif not path.is_file() or path.resolve() != path or path.stat().st_size != item["size"]:
            missing.append(f"missing or invalid tool: {item['name']}")
        else:
            with path.open("rb") as stream:
                tools._check_architecture(stream, target)
                stream.seek(0)
                if hashlib.file_digest(stream, "sha256").hexdigest() != item["sha256"]:
                    missing.append(f"SHA-256 mismatch: {item['name']}")
    return missing


def plan(target, stage):
    config = json.loads((HERE / "targets.json").read_text("utf-8"))
    lock = tools.read_lock()
    if set(config["targets"]) != set(TARGETS) or lock["edition"] != "bundled":
        raise ValueError("invalid target set or media edition")
    native = config["targets"][target]
    windows = target == "windows-x64"
    extension = "zip" if windows else "dmg"
    triples = {
        "windows-x64": "x86_64-pc-windows-msvc",
        "macos-arm64": "aarch64-apple-darwin",
        "macos-x64": "x86_64-apple-darwin",
    }
    if native["extension"] != extension or native["triple"] != triples[target]:
        raise ValueError("target configuration mismatch")
    version = tomllib.loads((ROOT / "pyproject.toml").read_text("utf-8"))["project"]["version"]
    filename = f"Kilidown-{version}-{target}.{extension}"
    base = Path("Kilidown" if windows else "Kilidown.app/Contents/MacOS")
    host = base / ("Kilidown.exe" if windows else "Kilidown")
    directory = base / "kilidown-backend"
    backend = directory / ("kilidown-backend.exe" if windows else "kilidown-backend")
    slot = lock["targets"][target]
    assets = [directory / "web/index.html"]
    if not windows:
        assets.append(base.parent / "Info.plist")
    layout = [host, backend, *assets, directory / "tools.lock.json"]
    layout.extend(directory / "tools" / target / item["name"] for item in slot["files"].values())
    for argv in (
        ["cli", "doctor", "--json"],
        ["mcp"],
        ["server"],
        ["worker"],
        ["probe", "yutto"],
        ["probe", "yt-dlp"],
    ):
        parse_role(argv)
    missing = config["missing"] + native["missing"]
    missing.extend(inspect_stage(stage, target, host, backend, assets, slot))
    missing.extend(signing_plan(target, os.environ)["missing"])
    missing.append("protected signing and final verification required")
    sha = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    manifest = {
        "target": target,
        "version": version,
        "sha": sha,
        "file": filename,
        "sha256": None,
        "smoke": None,
        "tools": slot["files"],
        "licenses": [slot["license"]],
    }
    return {
        "target": target,
        "triple": native["triple"],
        "artifact": filename,
        "files": [filename + suffix for suffix in ("", ".sha256", ".sbom.json", ".manifest.json")],
        "layout": [path.as_posix() for path in layout],
        "onedir": {"source": "dist/kilidown-backend/", "destination": directory.as_posix() + "/"},
        "roles": list(Role),
        "missing": missing,
        "templates": {
            "manifest": manifest,
            "sha256": "<64 hex digits after final signing>",
            "sbom": {
                "name": "Kilidown",
                "version": version,
                "target": target,
                "components": [
                    {
                        "name": name,
                        "version": slot["version"],
                        "sha256": item["sha256"],
                        "license": slot["license"],
                    }
                    for name, item in slot["files"].items()
                ],
            },
        },
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--target", required=True, choices=TARGETS)
    parser.add_argument("--stage", type=Path, help="Root of the expanded ZIP or mounted DMG")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    stage = args.stage or ROOT / "dist" / args.target
    try:
        report = plan(args.target, stage.resolve())
    except (OSError, Failure, KeyError, TypeError, ValueError, subprocess.SubprocessError) as exc:
        parser.error(f"invalid packaging inputs: {exc}")
    print(json.dumps(report, indent=2))
    return int(not args.dry_run and bool(report["missing"]))


if __name__ == "__main__":
    raise SystemExit(main())
