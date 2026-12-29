"""Offline Windows development benchmark. Run with uv run --locked python scripts/perf/benchmark.py."""

import argparse
import json
import math
import os
import platform
import runpy
import statistics
import subprocess
import sys
import tempfile
import time
from collections import defaultdict
from contextlib import contextmanager
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.dont_write_bytecode = True
sys.path.insert(0, str(ROOT))
from desktop import probe_host, stage_ui

BVID = "BV1xx411c7mD"
TEMP_KEYS = (
    "TEMP",
    "TMP",
    "TMPDIR",
    "APPDATA",
    "LOCALAPPDATA",
    "XDG_CACHE_HOME",
    "XDG_CONFIG_HOME",
    "HOME",
    "USERPROFILE",
)


def summary(samples):
    ordered = sorted(samples)
    return {
        "median": statistics.median(ordered),
        "p95": ordered[math.ceil(len(samples) * 0.95) - 1],
        "samples": samples,
    }


def elapsed(start):
    return round((time.perf_counter() - start) * 1000, 3)


def inventory(staging):
    web = ROOT / "web"
    brand = ROOT / "assets/brand"
    assets = [
        p
        for folder in (web, brand)
        for p in folder.rglob("*")
        if p.is_file()
        and p.suffix in {".js", ".mjs", ".html", ".css", ".svg", ".png", ".ico", ".webp"}
        and not stage_ui.EXCLUDED.search(p.relative_to(folder).as_posix())
    ]
    sizes = {p.relative_to(ROOT).as_posix(): p.stat().st_size for p in assets}
    manifest = stage_ui.stage_ui(staging)
    site = ROOT / ".venv/Lib/site-packages"
    packages = {
        folder.name: sum(p.stat().st_size for p in folder.rglob("*") if p.is_file())
        for folder in site.iterdir()
        if folder.is_dir() and not folder.name.endswith(".dist-info")
    }

    def largest(entries, count):
        return dict(sorted(entries.items(), key=lambda item: (-item[1], item[0]))[:count])

    return {
        "assets_bytes": {
            "total": sum(sizes.values()),
            "staged": sum((staging / name).stat().st_size for name in manifest["sha256"]),
            "features": sum(v for k, v in sizes.items() if k.startswith("web/features/")),
            "brand": sum(v for k, v in sizes.items() if k.startswith("assets/brand/")),
            "top10": largest(sizes, 10),
        },
        "dependencies_bytes": {"total": sum(packages.values()), "top15": largest(packages, 15)},
    }


def make_home(folder):
    folder.mkdir()
    archive = json.dumps(str(folder.parent / "archive"))
    (folder / "config.toml").write_text(f"[roots]\ndefault={archive}\n", encoding="utf8")
    return folder


def memory(process):
    import win32process

    return win32process.GetProcessMemoryInfo(int(process._handle))


def launch(home, *args, pipes=False):
    # Own the interpreter PID directly, as in desktop/probe_host.py.
    env = dict(os.environ, KILIDOWN_HOME=str(home), __PYVENV_LAUNCHER__=sys.executable)
    return subprocess.Popen(
        [sys._base_executable, "-s", *args],
        cwd=ROOT,
        env=env,
        stdin=subprocess.PIPE if pipes else subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )


def cli(home, args):
    start = time.perf_counter()
    with launch(home, "-m", "kilidown", *args) as process:
        try:
            output, _ = process.communicate(timeout=90)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()
            raise
        duration = elapsed(start)
        peak = memory(process)["PeakWorkingSetSize"]
        if process.returncode or not output:
            raise RuntimeError(f"{args[0]} failed with exit code {process.returncode}")
        if args[0] == "doctor" and not json.loads(output)["ok"]:
            raise RuntimeError("doctor failed")
        return duration, peak


class SyntheticMedia:
    def video_info(self, value):
        return {"bvid": BVID, "title": "Synthetic", "pages": [{"cid": 1337, "part": "P1"}]}, 1

    def media_from_info(self, info, page):
        from kilidown.domain import Media

        return Media(BVID, 1337, 1, "Synthetic", "UP", "2026-01-01", 1, "")

    def formats(self, media):
        return {
            "tracks": [
                {"type": "video", "id": 80, "codecs": "avc1", "height": 1080},
                {"type": "audio", "id": 30280, "codecs": "mp4a"},
            ]
        }

    def languages(self, media):
        return []


def synthetic_sidecar():
    from kilidown.core.client import Client

    Client.remote = lambda self: SyntheticMedia()
    runpy.run_module("kilidown.entrypoints.desktop", run_name="__main__")


class TimedProbe(probe_host.Probe):
    def request(self, path, **kwargs):
        # Probe.start has validated the ready frame immediately before its first request.
        if not hasattr(self, "ready"):
            self.ready = time.perf_counter()
        return super().request(path, **kwargs)


@contextmanager
def sidecar(home, synthetic=False):
    probe = TimedProbe()
    start = time.perf_counter()
    if synthetic:
        code = "from scripts.perf.benchmark import synthetic_sidecar; synthetic_sidecar()"
        process = launch(home, "-c", code, pipes=True)
    else:
        process = probe_host.launch(home)
    with process:
        try:
            probe.start(process, timeout=30)
            yield probe, process, round((probe.ready - start) * 1000, 3), elapsed(start)
            process.stdin.close()
            if process.wait(timeout=5):
                raise RuntimeError("Sidecar shutdown failed")
        finally:
            if process.poll() is None:
                process.kill()
                process.wait(timeout=5)


def measure(folder, rounds):
    timings = defaultdict(list)
    working_sets = defaultdict(list)

    def request(probe, route, **kwargs):
        start = time.perf_counter()
        data = probe.request("/api/" + route, timeout=15, **kwargs)
        timings[route].append(elapsed(start))
        return data

    for index in range(rounds):
        for name, args in (("help", ["--help"]), ("doctor", ["doctor", "--json"])):
            home = make_home(folder / f"{name}-{index}")
            for state in ("cold", "warm"):
                duration, peak = cli(home, args)
                timings[f"{name}_{state}"].append(duration)
                working_sets[f"{name}_{state}_peak"].append(peak)
        with sidecar(make_home(folder / f"desktop-{index}")) as (probe, process, ready, healthy):
            timings["handshake"].append(ready)
            timings["through_health"].append(healthy)
            for route in ("health", "bootstrap", "auth/status", "basket", "jobs", "library"):
                request(probe, route)
            time.sleep(0.5)
            info = memory(process)
            working_sets["sidecar_idle"].append(info["WorkingSetSize"])
            working_sets["sidecar_peak"].append(info["PeakWorkingSetSize"])

        with sidecar(make_home(folder / f"media-{index}"), synthetic=True) as (probe, *_):
            token = probe.request("/api/bootstrap")["csrf_token"]
            headers = {"Origin": probe.origin, "X-Kilidown-Token": token}
            for route in ("explore", "inspect"):
                request(probe, route, headers=headers, body={"input": BVID})
            body = {"bvid": BVID, "cid": 1337, "constraints": {"codec": "AVC", "audio_id": 30280}}
            request(probe, "tracks/plan", headers=headers, body=body)

    return {
        "rounds": rounds,
        "environment": {
            "os": platform.platform(),
            "python": platform.python_version(),
            "arch": platform.machine(),
            "logical_cpus": os.cpu_count(),
        },
        "latency_ms": {name: summary(values) for name, values in timings.items()},
        "working_set_bytes": {name: summary(values) for name, values in working_sets.items()},
        **inventory(folder / "ui"),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rounds", type=int, default=3)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    if args.rounds < 1:
        parser.error("--rounds must be positive")
    tmp = ROOT / ".kilidown-tmp"
    if sys.platform != "win32":
        parser.error("Windows development checkout required")
    stage_ui.check_path(tmp)
    if Path(ROOT.anchor).stat().st_dev == Path("C:/").stat().st_dev:
        parser.error("Use a non-C volume")
    tmp.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=tmp, prefix="perf-") as directory:
        os.environ.update(dict.fromkeys(TEMP_KEYS, directory))
        os.environ.update(PYTHONDONTWRITEBYTECODE="1", PYTHONNOUSERSITE="1", PYTHONUTF8="1")
        os.environ.pop("FFREPORT", None)
        result = measure(Path(directory), args.rounds)
    print(json.dumps(result, indent=None if args.json else 2, allow_nan=False))


if __name__ == "__main__":
    main()
