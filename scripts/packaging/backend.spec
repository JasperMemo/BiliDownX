"""Build a native directory bundle on each supported runner."""

import platform
import sys
from pathlib import Path

from PyInstaller.utils.hooks import (
    collect_data_files,
    collect_dynamic_libs,
    collect_submodules,
    copy_metadata,
)

root = Path(SPECPATH).resolve().parents[1]
targets = {
    ("win32", "amd64"): "windows-x64",
    ("darwin", "arm64"): "macos-arm64",
    ("darwin", "x86_64"): "macos-x64",
}
target = targets.get((sys.platform, platform.machine().lower()))
if not target:
    raise SystemExit("Unsupported backend target")

bridges = {
    "windows": [
        "pywintypes",
        "win32api",
        "win32con",
        "win32crypt",
        "win32file",
        "win32job",
        "win32security",
    ],
    # Security and CoreFoundation are loaded from system frameworks by ctypes.
    "macos": ["ctypes", "kilidown.adapters.auth.keychain"],
}
hidden = bridges[target.split("-")[0]] + ["yutto._core", "biliass._core", "curl_cffi._wrapper"]
binaries = []
datas = [(str(root / "scripts/packaging/tools.lock.json"), ".")]
for distribution in ("kilidown", "yutto", "biliass", "curl-cffi", "Pillow", "mcp", "yt-dlp", "certifi"):
    for source, destination in copy_metadata(distribution):
        # Omit editable-install direct_url.json, RECORD and build host paths.
        datas.append((str(Path(source) / "METADATA"), destination))

excluded = [
    "test",
    "tests",
    "pytest",
    "demo",
    "mock",
    "web.demo",
    "web.js.mock",
    "credentials",
    "cookies",
    "user_data",
    ".kilidown",
]


def runtime_module(name):
    return not set(name.split(".")).intersection(excluded)


for package in ("yutto", "biliass", "curl_cffi", "PIL", "mcp", "yt_dlp", "certifi", "uvicorn"):
    hidden.extend(collect_submodules(package, filter=runtime_module))
    binaries.extend(collect_dynamic_libs(package))
    datas.extend(
        collect_data_files(
            package,
            excludes=[
                "**/tests/**",
                "**/test/**",
                "**/demo/**",
                "**/mock/**",
                "**/.env*",
                "**/*credential*",
                "**/*cookie*",
                "**/*secret*",
                "**/*.key",
                "**/*.sqlite*",
            ],
        )
    )

# Only release assets enter the bundle. Never recurse through a workspace.
assets = {
    "web": ["index.html"],
    "web/art": ["coast.svg"],
    "web/styles": ["console.css"],
    "web/js": [
        "api.js",
        "app.js",
        "archive.js",
        "jobs.js",
        "model.js",
        "theme.js",
        "ui.js",
        "workspace.js",
    ],
    "web/features/basket": ["basket.js"],
    "web/features/explore": ["navigation.mjs"],
    "web/features/relocate": ["relocate.js"],
    "web/features/tracks": ["tracks.mjs"],
    "assets/brand": [
        "brand.css",
        "favicon.ico",
        "icon.png",
        "icon.svg",
        "kilidown.svg",
        "kilidown-dark.svg",
    ],
}
for folder, names in assets.items():
    for name in names:
        source = root / folder / name
        if source.resolve(strict=True) != source:
            raise SystemExit("Redirected release asset")
        datas.append((str(source), folder))

analysis = Analysis(
    [str(root / "scripts/packaging/roles.py")],
    pathex=[str(root / "src")],
    binaries=binaries,
    datas=datas,
    hiddenimports=hidden,
    excludes=excluded,
)
pyz = PYZ(analysis.pure)
exe = EXE(
    pyz,
    analysis.scripts,
    [],
    exclude_binaries=True,
    contents_directory=".",
    name="kilidown-backend",
    console=True,
    upx=False,
)
bundle = COLLECT(
    exe,
    analysis.binaries,
    analysis.datas,
    name="kilidown-backend",
    upx=False,
)
