"""Static packaging contracts, runnable on either Mac without application fixtures."""

import json
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
PACKAGING = ROOT / "scripts" / "packaging"
TARGETS = json.loads((PACKAGING / "targets.json").read_text(encoding="utf-8"))["targets"]
RUNNERS = {
    "windows-x64": "windows-2025",
    "macos-arm64": "macos-15",
    "macos-x64": "macos-15-intel",
}


def workflow(name):
    path = ROOT / ".github" / "workflows" / f"{name}.yml"
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def commands(job):
    return "\n".join(step.get("run", "") for step in job["steps"])


def plan(*args):
    return subprocess.run(
        [sys.executable, str(PACKAGING / "plan.py"), *args],
        check=False,
        capture_output=True,
        text=True,
        timeout=15,
    )


@pytest.mark.parametrize("name", ["ci", "package", "release"])
def test_permissions_and_runners(name):
    data = workflow(name)
    assert data["permissions"] == {"contents": "read"}
    for key, job in data["jobs"].items():
        assert "continue-on-error" not in job
        if (name, key) == ("release", "publish"):
            assert job["permissions"] == {"contents": "write"}
        else:
            assert "permissions" not in job
        if "uses" in job:
            assert job["uses"].startswith("./.github/workflows/")
            continue
        if "strategy" in job:
            assert job["strategy"]["fail-fast"] is False
            assert job["runs-on"] == "${{ matrix.runner }}"
            matrix = job["strategy"]["matrix"]
            assert set(matrix) == {"include"}
            assert len(matrix["include"]) == 3
            assert {row["target"]: row["runner"] for row in matrix["include"]} == RUNNERS
        else:
            assert job["runs-on"] in RUNNERS.values()
        for step in job["steps"]:
            assert "continue-on-error" not in step
            if step.get("uses", "").startswith("actions/checkout@"):
                assert step["with"] == {"persist-credentials": False}


def test_ci_contract():
    ci = workflow("ci")
    assert set(ci["on"]) == {"pull_request", "push", "workflow_call"}
    assert set(ci["on"]["push"]["branches"]) == {"main", "integration/**"}
    assert "pull_request.number" in ci["concurrency"]["group"]
    checks = ci["jobs"]["checks"]
    assert "strategy" in checks
    for command in (
        "uv lock --check",
        "uv sync --locked",
        "ruff check .",
        "ruff format --check .",
        "node --check",
        "ffmpeg",
        "ffprobe",
        "platform.machine()",
        "uname -m",
    ):
        assert command in commands(checks)
    assert {step["if"]: step["run"] for step in checks["steps"] if "pytest" in step.get("run", "")} == {
        "runner.os == 'Windows'": "uv run --locked pytest -q -ra",
        "runner.os == 'macOS'": "uv run --locked pytest --noconftest -q tests/test_packaging_config.py",
    }
    gate = ci["jobs"]["native-ready"]
    assert gate["needs"] == "checks"
    assert gate["if"] == "always()"
    assert "exit 1" in commands(gate)


def test_package_requires_same_revision_ci():
    package = workflow("package")
    assert set(package["on"]) == {"workflow_dispatch", "workflow_call"}
    ci = package["jobs"]["ci"]
    assert ci["uses"] == "./.github/workflows/ci.yml"
    assert "github.ref_protected" in ci["if"]
    job = package["jobs"]["candidate"]
    assert job["needs"] == "ci" and "if" not in job
    assert "strategy" in job
    assert "plan.py --target ${{ matrix.target }}" in commands(job)
    assert "--dry-run" not in commands(job)
    for requirement in ("doctor --json", "MCP handshake", "SHA-256", "SBOM", "throw "):
        assert requirement in commands(job)
    upload = job["steps"][-1]
    assert upload["uses"].startswith("actions/upload-artifact@")
    assert upload["with"]["name"] == "candidate-${{ github.sha }}-${{ matrix.target }}"
    assert upload["with"]["if-no-files-found"] == "error"
    assert upload["with"]["overwrite"] is False


def test_protected_release_fails_closed():
    release = workflow("release")
    assert release["on"] == {"push": {"tags": ["v*.*.*"]}}
    assert release["concurrency"] == {
        "group": "release-${{ github.ref_name }}",
        "cancel-in-progress": False,
    }
    jobs = release["jobs"]
    assert "github.ref_protected" in jobs["source"]["if"]
    for marker in ("^v", "pyproject.toml", "git rev-parse HEAD", "GITHUB_SHA"):
        assert marker in commands(jobs["source"])
    assert jobs["package"]["uses"] == "./.github/workflows/package.yml"
    for job, prerequisite in (
        ("package", "source"),
        ("manifests", "package"),
        ("sign", "manifests"),
        ("publish", "sign"),
    ):
        assert jobs[job]["needs"] == prerequisite
        assert "if" not in jobs[job]
    for field in (*RUNNERS, "manifest.sha", "manifest.version", "manifest.target", "Get-FileHash"):
        assert field in commands(jobs["manifests"])
    sign = jobs["sign"]
    assert sign["environment"] == "signing"
    assert all("uses" not in step for step in sign["steps"])
    assert sign["steps"][0]["run"].strip().startswith("throw ")
    assert "if" not in sign["steps"][0]
    publish = commands(jobs["publish"])
    assert "!$release.isDraft" in publish and "throw " in publish
    assert "--clobber" not in publish


def test_unique_native_plans():
    assert {key: value["runner"] for key, value in TARGETS.items()} == RUNNERS
    version = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
    result = plan("--all", "--dry-run")
    assert result.returncode == 0, result.stderr
    plans = json.loads(result.stdout)
    assert sorted(item["target"] for item in plans) == sorted(RUNNERS)
    files = set()
    for item in plans:
        target = item["target"]
        assert TARGETS[target]["triple"] in item["tools"]
        assert {"signing", "native smoke", "freezer + hooks lock"} <= set(item["missing"])
        if target.startswith("macos"):
            assert "macOS runtime" in item["missing"]
        extension = "zip" if target == "windows-x64" else "dmg"
        filename = f"Kilidown-{version}-{target}.{extension}"
        assert item["files"] == [
            filename + suffix for suffix in ("", ".sha256", ".sbom.json", ".manifest.json")
        ]
        assert files.isdisjoint(item["files"])
        files.update(item["files"])
        blocked = plan("--target", target)
        assert blocked.returncode == 1
        assert json.loads(blocked.stdout) == [item]


@pytest.mark.parametrize("args", [(), ("--target", "linux-x64"), ("--all", "--target", "windows-x64")])
def test_invalid_selection(args):
    result = plan(*args)
    assert result.returncode == 2
    assert not result.stdout
