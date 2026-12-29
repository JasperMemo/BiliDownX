import json
import math
import os
import statistics
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]

# Loaded by the benchmark and its Python children at interpreter startup. Exit
# immediately so CLI/HTTP error handlers cannot hide a forbidden operation.
AUDIT = r"""
import os
import sys

def audit(event, args):
    if event == "socket.connect" and args[1][0] != "127.0.0.1":
        os._exit(91)
    if event == "open":
        flags = args[2]
        if not flags & (os.O_CREAT | os.O_WRONLY | os.O_RDWR | os.O_TRUNC | os.O_APPEND):
            return
        paths = args[:1]
    elif event in {"os.remove", "os.mkdir", "os.rmdir", "sqlite3.connect"}:
        paths = args[:1]
    elif event in {"os.rename", "os.link", "os.symlink"}:
        paths = args[:2]
    else:
        return
    for path in paths:
        if isinstance(path, int) or os.fsdecode(path) in (os.devnull, ":memory:"):
            continue
        target = os.path.normcase(os.path.realpath(path))
        root = os.path.normcase(os.environ["PERF_TEST_ROOT"])
        if target != root and not target.startswith(root + os.sep):
            os._exit(92)

sys.addaudithook(audit)
with open(os.environ["PERF_AUDIT_LOG"], "a") as log:
    log.write(str(os.getpid()) + "\n")
"""


@pytest.mark.skipif(sys.platform != "win32", reason="Windows WorkingSet benchmark")
def test_perf_smoke(tmp_path):
    assert ROOT.drive.lower() != "c:"
    (tmp_path / "sitecustomize.py").write_text(AUDIT, encoding="utf8")
    log = tmp_path / "audit.log"
    env = dict(
        os.environ,
        PYTHONPATH=str(tmp_path),
        PYTHONDONTWRITEBYTECODE="1",
        PERF_TEST_ROOT=str((ROOT / ".kilidown-tmp").resolve()),
        PERF_AUDIT_LOG=str(log),
    )
    result = subprocess.run(
        [sys.executable, "scripts/perf/benchmark.py", "--rounds", "2", "--json"],
        cwd=ROOT,
        env=env,
        capture_output=True,
        timeout=240,
        check=True,
    )
    # Parent plus four CLI and two Sidecar interpreters per round.
    assert len(log.read_text().splitlines()) >= 13
    data = json.loads(result.stdout)
    assert data["rounds"] == 2
    assert {"os", "python", "arch", "logical_cpus"} <= data["environment"].keys()
    assert {
        "help_cold",
        "help_warm",
        "doctor_cold",
        "doctor_warm",
        "handshake",
        "through_health",
        "health",
        "bootstrap",
        "auth/status",
        "explore",
        "inspect",
        "basket",
        "jobs",
        "library",
        "tracks/plan",
    } <= data["latency_ms"].keys()
    assert {
        "help_cold_peak",
        "help_warm_peak",
        "doctor_cold_peak",
        "doctor_warm_peak",
        "sidecar_idle",
        "sidecar_peak",
    } <= data["working_set_bytes"].keys()
    for group in ("latency_ms", "working_set_bytes"):
        for metric in data[group].values():
            samples = metric["samples"]
            assert len(samples) == 2
            assert all(math.isfinite(v) and v >= 0 for v in samples)
            assert metric["median"] == statistics.median(samples)
            assert metric["p95"] == max(samples)
    for group, count in (("assets_bytes", 10), ("dependencies_bytes", 15)):
        sizes = data[group]
        top = list(sizes[f"top{count}"].values())
        assert len(top) == count and top == sorted(top, reverse=True)
        assert all(type(n) is int and n > 0 for n in top)
        assert sum(top) <= sizes["total"] < math.inf
    assets = data["assets_bytes"]
    assert 0 < assets["staged"] <= assets["total"]
    assert 0 < assets["features"] < assets["total"]
    assert 0 < assets["brand"] < assets["total"]
