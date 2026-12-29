"""Offline P0.5 integration tests with real codecs and isolated settings."""

import io
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from PIL import Image

from kilidown.adapters.downloaders import binary, probe
from kilidown.adapters.postprocess import verified
from kilidown.core.presets import get_preset, save_preset
from kilidown.core.template import render, root_for
from kilidown.core.worker import Worker
from kilidown.domain import Failure
from kilidown.schemas import Assets, Overrides, Request


def cli(*args, code=0):
    result = subprocess.run(
        [sys.executable, "-I", "-m", "kilidown", *args, "--json"],
        capture_output=True,
        timeout=15,
        check=False,
    )
    assert result.returncode == code, result.stdout
    return json.loads(result.stdout)


def test_preset_freeze_cli(client):
    template = "{uploader}/{pubdate:%Y-%m}/{p_index:03d}_{title}"
    conf = cli(
        "presets",
        "create",
        "mine",
        "--base",
        "audio_podcast",
        "--audio-format",
        "flac",
        "--cover",
        "webp",
        "--danmaku",
        "both",
        "--naming-template",
        template,
    )["data"]
    assert conf["container"] == "flac" and conf["format"]["audio_policy"] == "transcode"
    assert cli("presets", "show", "mine")["data"] == conf
    cli("presets", "create", "mine", code=11)
    cli("presets", "update", "archive_4k", code=12)
    cli("presets", "save", "../../unsafe", code=2)
    cli("get", "AV1", "--preset", "mine", "--audio-policy", "copy", "--dry-run", code=2)
    cli("get", "AV1", "--audio-format", "mp3", "--dry-run", code=2)
    assert cli("get", "AV1", "--danmaku", "--dry-run")["data"]["effective"]["assets"]["danmaku"] == "xml"
    client.request(Request(inputs=["AV1"], preset="mine", assets=Assets(danmaku="xml")))
    assert cli("presets", "update", "mine", "--audio-format", "mp3")["data"]["container"] == "mp3"
    queued = client.store.claim("mock")["spec"]
    assert queued["format"] == {"audio_codec": "flac", "audio_policy": "transcode"}
    assert queued["assets"]["cover"] == "webp" and queued["assets"]["danmaku"] == "xml"
    assert queued["naming_template"] == template


def test_templates_restricted(media):
    p = render(
        root_for(),
        "{pubdate:%Y_%m_%d}/{p_index:04d}_{quality}_{codec}",
        media,
        "archive_4k",
        probe={"height": 1600, "video_codec": "hevc"},
    )
    assert p.parent.name == "2026_12_12" and p.name.startswith("0002_1600p_hevc_")
    for text in (
        "{pubdate:%c}",
        "{pubdate:../../%Y}",
        "{title:010d}",
        "{p_index:999999d}",
        "{title.__class__}",
        "{p_index:{title}}",
        "{codec!r}",
        "{title}:bad",
        "{x}",
    ):
        with pytest.raises(Failure):
            render(root_for(), text, media, "archive_4k")


@pytest.mark.parametrize(
    ("size", "accept"),
    [
        ("3840x1600", True),
        ("3840x1650", True),
        ("2560x1600", False),
        ("1920x1080", False),
        ("3840x1080", False),
    ],
)
def test_scope_4k(tmp_path, size, accept):
    dest = tmp_path / "test.mkv"
    subprocess.run(
        [
            binary("ffmpeg"),
            "-loglevel",
            "error",
            "-nostdin",
            "-f",
            "lavfi",
            "-i",
            f"color=s={size}:r=1:d=1",
            "-f",
            "lavfi",
            "-i",
            "anullsrc=d=1",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-threads",
            "2",
            "-c:a",
            "aac",
            str(dest),
        ],
        check=True,
        timeout=15,
    )
    if accept:
        assert probe(dest, "archive_4k", 1)["height"] == int(size.split("x")[1])
    else:
        with pytest.raises(Failure, match="4K"):
            probe(dest, "archive_4k", 1)


@pytest.fixture
def offline(client, media, monkeypatch, tmp_path):
    source = tmp_path / "source.m4a"
    subprocess.run(
        [
            binary("ffmpeg"),
            "-loglevel",
            "error",
            "-nostdin",
            "-f",
            "lavfi",
            "-i",
            "anullsrc=r=48000:d=1",
            "-c:a",
            "aac",
            str(source),
        ],
        check=True,
        timeout=15,
    )
    actions = []

    class FakeBili:
        def resolve(self, ref):
            return media

        def formats(self, m):
            return {"tracks": [{"type": "audio", "id": 30280, "bandwidth": 128000}]}

        def languages(self, m):
            return []

        def request(self, url, binary=False):
            actions.append(url)
            if "comment." in url:
                return b'<i><d p="0.5,1,25,16777215,1,0,a,1">hello</d></i>'
            out = io.BytesIO()
            Image.new("RGB", (24, 24)).save(out, "PNG")
            return out.getvalue()

    def copy(self, m, work, preset, cookies, tick):
        actions.append("audio")
        output = work / "media.m4a"
        shutil.copyfile(source, output)
        return output

    monkeypatch.setattr(Worker, "session", lambda *args: FakeBili())
    monkeypatch.setattr("kilidown.adapters.downloaders.YuttoAdapter.execute", copy)

    def submit(**kwargs):
        kwargs.setdefault("preset", "audio_podcast")
        job = client.request(Request(inputs=[media.bvid], **kwargs))
        Worker(client.store, client.vault).run(0)
        result = client.status(job["job_id"], detail="assets")
        assert result["status"] == "completed", result
        return result

    return submit, actions


def test_variants_and_shared_target(offline, client, media):
    submit, actions = offline
    one = submit(
        assets={"cover": "jpg", "danmaku": "xml", "subtitles": False}, naming_template="{year}/{title}"
    )
    assert len(actions) == 3
    save_preset(
        "alias",
        "audio_podcast",
        Overrides(
            naming_template="{pubdate:%Y}/{title}",
            assets=Assets(cover="webp", danmaku="both", subtitles=False),
        ),
    )
    two = submit(preset="alias")
    assert one["items"][0]["archive_id"] == two["items"][0]["archive_id"]
    assert len(actions) == 3 and client.library()["total"] == 1
    assets = {r["format"]: r for r in two["assets"]}
    assert {"xml", "ass", "jpg", "webp", "m4a"} <= assets.keys()
    assert all(verified(row) for row in assets.values())
    with Image.open(assets["webp"]["abs_path"]) as cover:
        assert cover.format == "WEBP"
    body = Path(assets["ass"]["abs_path"]).read_text("utf-8-sig")
    assert "[Events]" in body and "Dialogue:" in body and "hello" in body
    assert submit(preset="alias")["dedup_hit"]


@pytest.mark.parametrize("fmt", ["mp3", "flac"])
def test_real_audio_conversion_from_verified_archive(offline, fmt):
    submit, actions = offline
    submit(assets={"cover": False, "subtitles": False})
    converted = submit(
        format={"audio_codec": fmt, "audio_policy": "transcode"},
        assets={"cover": False, "subtitles": False},
    )
    asset = next(a for a in converted["assets"] if a["format"] == fmt)
    assert verified(asset) and actions == ["audio"]
    assert asset["probe"]["source_lossy"] and not asset["probe"]["lossless_source"]
    assert probe(Path(asset["abs_path"]), "audio_podcast", 1, audio_codec=fmt)["audio_codec"] == fmt
    if fmt == "flac":
        assert any(w["code"] == "SOURCE_LOSSY_AAC" for w in converted["warnings"])


def test_both_single_xml_fetch(offline):
    submit, actions = offline
    result = submit(
        assets={"danmaku": "both", "subtitles": False, "cover": False}, format={"audio_codec": "mp3"}
    )
    assert sum("comment." in a for a in actions) == 1
    assert {a["format"] for a in result["assets"]} == {"mp3", "xml", "ass", "json", "nfo"}


async def test_mcp_custom_preset(client):
    from mcp import Client as MCP

    from kilidown.entrypoints.mcp import build

    save_preset("pod", "audio_podcast", Overrides(assets=Assets(cover="webp", danmaku="ass")))
    async with MCP(build(client)) as conn:
        r = await conn.call_tool(
            "download_media",
            {
                "input": "AV1",
                "preset": "pod",
                "format": {"audio_codec": "flac"},
                "assets": {"danmaku": "both"},
                "dry_run": True,
            },
        )
        assert not r.is_error, r
        opts = r.structured_content["effective"]
        assert opts["format"]["audio_policy"] == "transcode"
        assert opts["assets"]["cover"] == "webp" and opts["assets"]["danmaku"] == "both"
        assert get_preset("pod").assets.danmaku == "ass"
