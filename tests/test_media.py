import io
import shutil
import subprocess
import sys
from dataclasses import replace
from types import SimpleNamespace
from xml.etree import ElementTree

import pytest
from PIL import Image

from kilidown.adapters.bilibili import Bili
from kilidown.adapters.downloaders import ENGINES, binary, checkpoint, probe, run_tree
from kilidown.adapters.postprocess import commit, manifest, metadata, transcript, verified
from kilidown.core.template import root_for
from kilidown.core.worker import Worker
from kilidown.domain import Failure
from kilidown.schemas import Assets, Request


@pytest.fixture(scope="session")
def sample(tmp_path_factory):
    root = tmp_path_factory.mktemp("ffprobe")
    for name, size in (("4k", "3840x2160"), ("low", "640x360")):
        subprocess.run(
            [
                binary("ffmpeg"),
                "-hide_banner",
                "-loglevel",
                "error",
                "-nostdin",
                "-f",
                "lavfi",
                "-i",
                f"color=black:s={size}:r=1:d=1",
                "-f",
                "lavfi",
                "-i",
                "anullsrc=d=1",
                "-c:v",
                "libx264",
                "-threads",
                "2",
                "-preset",
                "ultrafast",
                "-c:a",
                "aac",
                str(root / (name + ".mkv")),
            ],
            timeout=20,
            check=True,
        )
    return root


def test_strict_4k(sample):
    assert probe(sample / "4k.mkv", "archive_4k", 1)["height"] == 2160
    with pytest.raises(Failure, match="4K"):
        probe(sample / "low.mkv", "archive_4k", 1)
    with pytest.raises(Failure, match="duration"):
        probe(sample / "4k.mkv", "archive_4k", 100)


@pytest.mark.parametrize("engine", list(ENGINES))
def test_real_engine_option_parsers(vault, store, media, tmp_path, monkeypatch, engine):
    adapter = ENGINES[engine](vault, store)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    with vault.credentials(engine, {}) as access:
        argv = adapter.argv(media, tmp_path, "archive_4k", access)
        assert not {"--auth-file", "--cookies", "--auth", "--sessdata"} & set(argv)
        assert media.url in argv
        if engine == "yutto":
            from yutto.cli.cli import cli
            from yutto.cli.request_adapter import download_request_from_namespace
            from yutto.validator import hydrate_auth, initial_validation

            monkeypatch.setattr(sys, "argv", argv)
            ns = cli().parse_args(argv[1:])
            initial_validation(ns)
            from kilidown.adapters.downloaders.yutto_cli import guest_auth

            assert hydrate_auth(ns) is None
            assert guest_auth(ns) is None
            req = download_request_from_namespace(ns)
            assert (
                req.access.vip_strict and req.stream.video_quality == 120 and req.output.format == "mkv"
            )
            assert req.network.proxy == "no" and not req.resources.danmaku and not req.scope.batch
        else:
            from yt_dlp import YoutubeDL, parse_options

            opts = parse_options(argv[1:]).ydl_opts
            assert opts["proxy"] == "" and "quality=120" in opts["format"]
            with YoutubeDL(opts) as dl:
                assert not list(dl.cookiejar) and not opts.get("cookiefile")
                selector = dl.build_format_selector(opts["format"])
                tracks = [
                    {
                        "format_id": "v",
                        "quality": 120,
                        "ext": "mp4",
                        "vcodec": "avc1",
                        "acodec": "none",
                        "url": "https://test.invalid/v",
                    },
                    {
                        "format_id": "a",
                        "ext": "m4a",
                        "acodec": "mp4a.40.2",
                        "vcodec": "none",
                        "url": "https://test.invalid/a",
                    },
                ]
                assert list(
                    selector(
                        {"formats": tracks, "has_merged_format": False, "incomplete_formats": False}
                    )
                )
    assert not list(tmp_path.rglob("engine-*"))


@pytest.mark.parametrize("engine", list(ENGINES))
def test_guest_launch_without_cookie_files(vault, store, media, tmp_path, monkeypatch, engine):
    def transfer(args, work, tick, store):
        assert not {"--cookies", "--cookies-from-browser", "--auth-file", "--auth", "--sessdata"} & set(
            args
        )
        assert not list(work.rglob("engine-*"))
        (work / "media.mp4").write_bytes(b"guest")

    monkeypatch.setattr("kilidown.adapters.downloaders.run_tree", transfer)
    output = ENGINES[engine](vault, store).execute(media, tmp_path, "archive_1080p", {}, None)
    assert output.read_bytes() == b"guest"


def test_checkpoint_isolation(media, tmp_path):
    formats = {"tracks": [{"id": 120, "identity": "abc"}]}
    first = checkpoint(tmp_path, media, "archive_4k", "yutto", formats)
    (first / "media_video.m4s").write_bytes(b"partial")
    assert first == checkpoint(tmp_path, media, "archive_4k", "yutto", formats)
    assert first != checkpoint(tmp_path, media, "archive_4k", "yt_dlp", formats)
    assert first != checkpoint(
        tmp_path, media, "archive_4k", "yutto", {"tracks": [{"id": 120, "identity": "other"}]}
    )
    assert first != checkpoint(tmp_path, replace(media, cid=3), "archive_4k", "yutto", formats)
    assert (first / "media_video.m4s").read_bytes() == b"partial"


def test_real_job_tree_and_risk(store, tmp_path):
    run_tree([sys.executable, "-c", "print('ready')"], tmp_path, lambda stage: None, store)
    with pytest.raises(Failure):
        run_tree(
            [sys.executable, "-c", "print('HTTP Error 412: blocked')"],
            tmp_path,
            lambda stage: None,
            store,
        )
    assert store.risk()["hits"] == 1


@pytest.mark.parametrize("status,code", [(200, -352), (412, None)])
def test_resolver_circuit(store, monkeypatch, status, code):
    monkeypatch.setattr(store, "pace", lambda: None)

    class Mock:
        calls = 0

        def get(self, *a, **kw):
            self.calls += 1
            return SimpleNamespace(status_code=status, content=b"{}", json=lambda: {"code": code})

    fake = Mock()
    b = Bili(store, session=fake)
    with pytest.raises(Failure):
        b.nav()
    with pytest.raises(Failure):
        b.nav()
    assert fake.calls == 1 and store.risk()["hits"] == 1


def test_resolve_only_one_p(store, monkeypatch, media):
    b = Bili(store)
    monkeypatch.setattr(
        b,
        "json",
        lambda *args: {
            "bvid": media.bvid,
            "pubdate": 1,
            "owner": {"name": "up"},
            "title": "x",
            "pages": [{"cid": 2}, {"cid": 3}],
        },
    )
    with pytest.raises(Failure, match="Choose"):
        b.resolve("AV42")
    assert b.resolve("AV42?p=2").cid == 3
    monkeypatch.setattr(b, "request", lambda *args, **kw: "https://example.invalid/redirect")
    with pytest.raises(Failure):
        b.resolve("https://b23.tv/A")


def test_publish_injection_and_reconcile(client, media):
    s = client.store
    root = root_for()
    work = root / ".kilidown-tmp" / "owned"
    work.mkdir(parents=True)
    j = s.submit({"inputs": [media.bvid]})
    t = s.claim("one")
    s.resolved(t, "k", "a", metadata(media))
    files = []
    for k, ext in [("metadata_json", "json"), ("nfo", "nfo")]:
        f = work / ("a." + ext)
        f.write_text("sample")
        files.append((k, "", f, {}))
    plan = manifest(media, {"root_id": "default", "preset": "archive_4k"}, "a", root / "dest", files, [])
    for phase in ("staged", "validated", "publishing"):
        s.publish(t, phase, plan)

    def crash(n):
        raise RuntimeError("crash")

    with pytest.raises(RuntimeError):
        commit(s, t, plan, crash)
    assert not client.library()["entries"]
    s.recover()
    assert Worker(s).run(0)
    assert len(client.summary("a")["assets"]) == 2 and s.status(j["job_id"])["status"] == "completed"
    assert s.one("select phase from publications")["phase"] == "committed"
    with pytest.raises(Failure):
        commit(s, t, plan)
    assert s.one("SELECT count(*) n FROM downloaded_assets")["n"] == 2


def test_never_overwrite_unknown(media):
    root = root_for()
    stage = root / ".kilidown-tmp"
    stage.mkdir(parents=True)
    src = stage / "a.json"
    src.write_text("new")
    (root / "metadata.json").write_text("mine")
    with pytest.raises(Failure, match="Unowned"):
        manifest(
            media,
            {"root_id": "default", "preset": "archive_4k"},
            "a",
            root,
            [("metadata_json", "", src, {})],
            [],
        )
    assert (root / "metadata.json").read_text() == "mine"


@pytest.mark.parametrize("engine", list(ENGINES))
def test_worker_4k_all_assets_and_delta(client, media, monkeypatch, sample, engine):
    vault = client.vault
    vault.save({"cookies": {"SESSDATA": "SYNTH_SESSDATA_MEDIA"}}, "guest")
    calls = []

    class Fake:
        def resolve(self, value):
            return media

        def formats(self, m):
            return {
                "available_qualities": [120],
                "tracks": [{"type": "video", "id": 120, "bandwidth": 10000}],
            }

        def languages(self, m):
            return [{"lan": "zh-CN", "subtitle_url": "mock"}]

        def request(self, url, binary=False):
            if url == "mock":
                return {"body": [{"from": 0, "to": 1, "content": "Hello"}]}
            if "comment." in url:
                return b"<i><d>msg</d></i>"
            buf = io.BytesIO()
            Image.new("RGB", (32, 32)).save(buf, "JPEG")
            return buf.getvalue()

    monkeypatch.setattr(Worker, "session", lambda self, auth: Fake())

    def transfer(self, media, work, preset, cookies, tick):
        assert cookies == {"SESSDATA": "SYNTH_SESSDATA_MEDIA"}
        calls.append(preset)
        return shutil.copyfile(sample / "4k.mkv", work / "media.mkv")

    monkeypatch.setattr(ENGINES[engine], "execute", transfer)

    def send(danmaku=False, preset="archive_4k"):
        j = client.request(
            Request(inputs=[media.url], engine=engine, preset=preset, assets=Assets(danmaku=danmaku))
        )
        assert Worker(client.store, vault).run(0)
        return client.status(j["job_id"], detail="assets")

    first = send()
    assert first["status"] == "completed", first
    assert send()["dedup_hit"]
    more = send(True)
    assert len(calls) == 1 and len(more["assets"]) == 6
    for a in more["assets"]:
        assert verified(a)
        if a["kind"] == "video":
            assert a["probe"]["width"] == 3840
        if a["kind"] == "subtitle":
            assert transcript(a) == "Hello"
        if a["kind"] == "nfo":
            assert ElementTree.parse(a["abs_path"]).findtext("title") == media.title
    assert send(False, "ai_transcript")["status"] == "completed"
    assert len(calls) == 1
    with pytest.raises(Failure):
        client.transcript(media.bvid)
    assert b"SYNTH_SESSDATA_MEDIA" not in client.store.path.read_bytes()
