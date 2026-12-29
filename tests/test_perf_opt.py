"""Exercise doctor through the bundled tool policy with synthetic PE files."""

import subprocess
import sys
from pathlib import Path

import pytest
import test_r0

from kilidown.adapters.downloaders import binary, tools
from kilidown.core.client import doctor
from kilidown.domain import Failure

pair = test_r0.pair


@pytest.fixture
def launches(pair, monkeypatch):
    directory, _ = pair
    calls = []

    def run(argv, **kwargs):
        path = Path(argv[0])
        if path.stem in tools.NAMES:
            assert path.parent == kwargs["cwd"] == directory
            assert kwargs["env"]["PATH"] == ""
            assert argv[1] == "-hide_banner"
            calls.append((path.stem, argv[-1]))
            output = test_r0.reports(path, argv[-1])
        elif argv[0] == sys.executable:
            assert argv[1:4] == ["-B", "-I", "-c"]
            output = "2.3.1\n"
        else:
            assert argv == [binary("yt-dlp"), "--ignore-config", "--version"]
            output = "2026.12.12\n"
        return subprocess.CompletedProcess(argv, 0, output.encode())

    monkeypatch.setattr(tools, "_query", test_r0.REAL_QUERY)
    monkeypatch.setattr(subprocess, "run", run)
    return calls


def test_doctor_reuses_only_current_preflight(pair, launches):
    directory, _ = pair
    assert doctor()["tools"] == {
        "ffmpeg": {"path": str(directory / "ffmpeg.exe"), "version": "ffmpeg version 9.1 Copyright"},
        "ffprobe": {"path": str(directory / "ffprobe.exe"), "version": "ffprobe version 9.1 Copyright"},
        "yutto": {"path": binary("yutto"), "version": "2.3.1"},
        "yt-dlp": {"path": binary("yt-dlp"), "version": "2026.12.12"},
    }
    assert launches == [
        ("ffmpeg", "-version"),
        ("ffprobe", "-version"),
        ("ffmpeg", "-formats"),
        ("ffprobe", "-formats"),
    ]

    launches.clear()
    probe = directory / "ffprobe.exe"
    probe.write_bytes(probe.read_bytes()[:-1] + b"!")
    with pytest.raises(Failure, match="FFMPEG_HASH"):
        doctor()
    assert launches == []


@pytest.mark.parametrize(
    "option,code", [("-version", "FFMPEG_VERSION"), ("-formats", "FFMPEG_CAPABILITY")]
)
def test_doctor_rejects_bad_probe(pair, monkeypatch, option, code):
    def query(path, flag):
        if path.stem == "ffprobe" and flag == option:
            return ""
        return test_r0.reports(path, flag)

    monkeypatch.setattr(tools, "_query", query)
    with pytest.raises(Failure) as error:
        doctor()
    assert error.value.code == code
