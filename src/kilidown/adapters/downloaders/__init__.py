"""Only the selected engine muxes. All other assets are owned by the archiver."""

import json
import math
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import uuid
from importlib.metadata import version
from pathlib import Path

import win32job

from kilidown.core.template import local_environment, within
from kilidown.domain import Capabilities, Failure, digest, require
from kilidown.schemas import PRESETS


def binary(name):
    if name in ("ffprobe", "ffmpeg"):
        path = Path("C:/ffmpeg/bin") / (name + ".exe")
        require(path.is_file(), "FFMPEG_MISSING")
    else:
        path = Path(sys.executable).parent / (name + ".exe")
        require(path.is_file(), "ENGINE_MISSING")
    return str(path)


def space(work, estimate=0):
    # One media job at a time per ledger. Account for both tracks and output.
    require(
        shutil.disk_usage(work).free >= max(128 * 1024**2, estimate * 2 + 128 * 1024**2), "DISK_FULL"
    )


def run_tree(argv, work, tick, store):
    job = win32job.CreateJobObject(None, "Kilidown-" + uuid.uuid4().hex)
    info = win32job.QueryInformationJobObject(job, win32job.JobObjectExtendedLimitInformation)
    info["BasicLimitInformation"]["LimitFlags"] |= win32job.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    win32job.SetInformationJobObject(job, win32job.JobObjectExtendedLimitInformation, info)
    env = {
        k: v
        for k, v in os.environ.items()
        if k.upper()
        in {
            "TEMP",
            "TMP",
            "WINDIR",
            "SYSTEMROOT",
            "LOCALAPPDATA",
            "USERPROFILE",
            "APPDATA",
            "PATHEXT",
            "COMSPEC",
        }
    }
    env.update(local_environment())
    env.update(
        PATH=os.pathsep.join(
            [
                str(Path(binary("ffmpeg")).parent),
                str(Path(sys.executable).parent),
                str(Path(os.environ["SYSTEMROOT"]) / "System32"),
            ]
        ),
        PYTHONUTF8="1",
        PYTHONIOENCODING="utf-8",
        NO_PROXY="*",
        NO_COLOR="1",
    )
    # Gate execution until the kill-on-close job owns the complete engine tree.
    gate = "import sys,subprocess;sys.exit(subprocess.call(sys.argv[1:],stdin=subprocess.DEVNULL) if sys.stdin.buffer.read(1)==b'1' else 1)"
    proc = subprocess.Popen(
        [sys.executable, "-B", "-I", "-c", gate, *argv],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        env=env,
        cwd=work,
        creationflags=subprocess.CREATE_NO_WINDOW,
        close_fds=True,
    )
    risk = []

    def consume():
        # No external command output is written to logs or forwarded to MCP.
        while line := proc.stdout.readline(8192):
            if not risk:
                if re.search(rb"(?<!\d)-352(?!\d)", line):
                    risk.append("RISK_CONTROL_352")
                elif re.search(
                    rb"(?:http(?: error)?|status(?: code)?|code)\D{0,8}412\b", line, re.IGNORECASE
                ):
                    risk.append("RATE_LIMITED_412")

    reader = threading.Thread(target=consume, daemon=True)
    try:
        win32job.AssignProcessToJobObject(job, int(proc._handle))
        reader.start()
        proc.stdin.write(b"1")
        proc.stdin.close()
        start = time.monotonic()
        while proc.poll() is None:
            if risk:
                raise store.hit(risk[0])
            tick("downloading")
            space(work)
            require(time.monotonic() - start < 21600, "NETWORK_TIMEOUT")
            try:
                proc.wait(timeout=1)
            except subprocess.TimeoutExpired:
                pass
        reader.join(2)
        if risk:
            raise store.hit(risk[0])
        require(
            proc.returncode == 0,
            "ENGINE_FAILED",
            "Downloader failed. Verify login, entitlement and engine health.",
        )
    finally:
        job.Close()
        if not proc.stdin.closed:
            proc.stdin.close()
        if proc.poll() is None:
            proc.kill()
        proc.wait(timeout=10)
        if reader.ident:
            reader.join(3)
        proc.stdout.close()


class Engine:
    capabilities = Capabilities("muxed_media", True, "stage")

    def __init__(self, vault, store):
        self.vault = vault
        self.store = store

    def execute(self, media, work, preset, cookies, tick):
        cfg = PRESETS[preset]
        require(cfg["mode"] != "assets_only")
        if preset == "archive_4k":
            require(cookies.get("SESSDATA"), "AUTH_REQUIRED")
        for p in work.rglob("*"):
            within(work, p)
        result = work / ("media." + cfg["container"])
        complete = within(work, work / "engine-complete.json")
        if result.exists():
            # A partial MKV may already have valid stream headers. Require a previous clean exit.
            try:
                require(
                    complete.is_file() and complete.read_text() == str(result.stat().st_size), "VERIFY"
                )
                probe(result, preset, media.duration_sec)
                return result
            except Failure as e:
                if e.code not in ("VERIFY", "QUALITY_UNAVAILABLE"):
                    raise
                result.rename(work / ("invalid-" + str(time.time_ns()) + "." + cfg["container"]))
        complete.unlink(missing_ok=True)
        with self.vault.credentials(self.name, cookies) as path:
            args = self.argv(media, work, preset, path)
            if self.name == "yutto":
                args = [
                    sys.executable,
                    "-B",
                    "-I",
                    "-m",
                    "kilidown.adapters.downloaders.yutto_cli",
                    *args[1:],
                ]
            run_tree(args, work, tick, self.store)
        require(within(work, result).is_file(), "VERIFY", "Missing expected media output")
        with complete.open("x") as f:
            f.write(str(result.stat().st_size))
        return result


class YuttoAdapter(Engine):
    name = "yutto"

    def argv(self, media, work, preset, path):
        config = work / "isolated.toml"
        if not config.exists():
            with config.open("x", encoding="utf8") as f:
                f.write("# isolated\n")
        require(within(work, config).read_bytes().strip() == b"# isolated", "PATH_INVALID")
        args = [
            binary("yutto"),
            "download",
            media.url,
            "--config",
            str(config),
            "--auth-file",
            str(path),
            "--proxy",
            "no",
            "--dir",
            str(work),
            "--tmp-dir",
            str(work),
            "--subpath-template",
            "media",
            "--ffmpeg-path",
            binary("ffmpeg"),
            "--no-progress",
            "--no-color",
            "--no-cover",
            "--no-danmaku",
            "--no-subtitle",
            "--no-chapter-info",
            "--num-workers",
            "2",
            "--fetch-workers",
            "1",
            "--jobs",
            "1",
            "--audio-quality",
            "30280",
        ]
        if preset == "audio_podcast":
            return args + ["--audio-only", "--output-format-audio-only", "m4a"]
        cfg = PRESETS[preset]
        return (
            args
            + [
                "--video-quality",
                str(cfg["quality"]),
                "--output-format",
                cfg["container"],
                "--vcodec",
                "hevc:copy",
                "--download-vcodec-priority",
                "hevc,avc,av1",
            ]
            + (["--login-strict", "--vip-strict"] if preset == "archive_4k" else [])
        )


class YtDlpAdapter(Engine):
    name = "yt_dlp"

    def argv(self, media, work, preset, path):
        args = [
            binary("yt-dlp"),
            "--ignore-config",
            "--no-plugin-dirs",
            "--no-cache-dir",
            "--no-playlist",
            "--no-update",
            "--use-extractors",
            "BiliBili",
            "--proxy",
            "",
            "--cookies",
            str(path),
            "--continue",
            "--no-overwrites",
            "--retries",
            "1",
            "--extractor-retries",
            "0",
            "--fragment-retries",
            "1",
            "--socket-timeout",
            "20",
            "--ffmpeg-location",
            str(Path(binary("ffmpeg")).parent),
            "--newline",
            "--no-progress",
            "--paths",
            str(work),
            "--paths",
            "temp:" + str(work),
            "-o",
            "media.%(ext)s",
        ]
        if preset == "audio_podcast":
            return args + ["-f", "bestaudio[ext=m4a][acodec^=mp4a]", media.url]
        quality = "quality=120" if preset == "archive_4k" else "quality<=80"
        return args + [
            "-f",
            f"bestvideo[{quality}]+bestaudio[acodec^=mp4a]",
            "--merge-output-format",
            PRESETS[preset]["container"],
            media.url,
        ]


ENGINES = {"yutto": YuttoAdapter, "yt_dlp": YtDlpAdapter}


def checkpoint(base, media, preset, engine, formats):
    tracks = sorted(formats["tracks"], key=digest)
    signature = {
        "cid": media.cid,
        "bvid": media.bvid,
        "preset": preset,
        "engine": engine,
        "version": version(engine),
        "tracks": tracks,
    }
    work = within(base, base / engine / digest(signature)[:20])
    work.mkdir(parents=True, exist_ok=True)
    ck = within(work, work / "checkpoint.json")
    if ck.exists():
        require(json.loads(ck.read_text()) == signature, "CONFLICT")
    else:
        require(not list(work.iterdir()), "CONFLICT", "Unowned staging data")
        with ck.open("x") as f:
            json.dump(signature, f)
    return work


def probe(path, preset, duration=0, *, audio_codec="aac", deep=False):
    try:
        data = subprocess.run(
            [
                binary("ffprobe"),
                "-v",
                "error",
                "-protocol_whitelist",
                "file",
                *(["-count_packets"] if deep else []),
                "-show_entries",
                "stream=codec_type,width,height,codec_name,nb_read_packets:format=duration,format_name",
                "-of",
                "json",
                str(path),
            ],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=600 if deep else 30,
            check=True,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        obj = json.loads(data.stdout)
        streams = obj["streams"]
        audio = next(s for s in streams if s["codec_type"] == "audio")
        video = next((s for s in streams if s["codec_type"] == "video"), {})
        if deep:
            require(not data.stderr.strip() and int(audio.get("nb_read_packets", "0")) > 0, "VERIFY")
            if video:
                require(int(video.get("nb_read_packets", "0")) > 0, "VERIFY")
        length = float(obj["format"]["duration"])
        require(
            math.isfinite(length)
            and length > 0
            and (not duration or abs(duration - length) <= max(3, duration * 0.03)),
            "VERIFY",
            "Unexpected media duration",
        )
        fmt = obj["format"]["format_name"].split(",")
        container = PRESETS[preset]["container"]
        if preset == "audio_podcast" and audio_codec in {"mp3", "flac"}:
            container = audio_codec
        expected = {"mkv": "matroska", "m4a": "mp4"}.get(container, container)
        require(expected in fmt, "VERIFY", "Unexpected container")
        if preset == "audio_podcast":
            require(not video and audio["codec_name"] == audio_codec, "VERIFY")
        else:
            require(video and video["width"] > 0 and video["height"] > 0, "VERIFY")
            if preset == "archive_4k":
                require(
                    max(video["width"], video["height"]) >= 3840
                    and min(video["width"], video["height"]) >= 1600,
                    "QUALITY_UNAVAILABLE",
                    "4K required. Lower resolution rejected.",
                )
        return {
            "width": video.get("width"),
            "height": video.get("height"),
            "video_codec": video.get("codec_name"),
            "audio_codec": audio["codec_name"],
            "duration_sec": length,
            "container": container,
        }
    except ValueError, KeyError, StopIteration, subprocess.SubprocessError, OSError:
        raise Failure("VERIFY", "FFprobe failed") from None
