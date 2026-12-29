"""Exercise the locked engines' real mux paths with synthetic offline tracks."""

import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from kilidown.adapters.downloaders import binary, probe


@pytest.fixture(scope="module")
def tracks(tmp_path_factory):
    root = tmp_path_factory.mktemp("raw")
    video = root / "video.mp4"
    audio = root / "audio.m4a"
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
            "color=black:s=3840x2160:r=1:d=1",
            "-f",
            "lavfi",
            "-i",
            "anullsrc=d=1",
            "-map",
            "0:v:0",
            "-c:v",
            "libx265",
            "-preset",
            "ultrafast",
            "-x265-params",
            "pools=2:log-level=error",
            str(video),
            "-map",
            "1:a:0",
            "-c:a",
            "aac",
            str(audio),
        ],
        timeout=20,
        check=True,
    )
    return video, audio


@pytest.mark.parametrize("engine", ["yutto", "yt_dlp"])
async def test_real_hevc_mux(tmp_path, tracks, engine):
    video, audio = tracks
    output = tmp_path / "media.mkv"
    if engine == "yutto":
        from yutto.downloader.media_muxer import MediaMuxer
        from yutto.utils.ffmpeg import FFmpeg

        FFmpeg.setup_ffmpeg_path(binary("ffmpeg"))
        plan = SimpleNamespace(
            paths=SimpleNamespace(output=output, video=video, audio=audio),
            video=True,
            audio=True,
            attach_hvc1_tag=True,
            video_save_codec="copy",
            audio_save_codec="copy",
            resources=SimpleNamespace(has_cover=False, has_chapter_info=False),
        )
        await MediaMuxer().mux(plan)
    else:
        from yt_dlp import YoutubeDL
        from yt_dlp.postprocessor.ffmpeg import FFmpegMergerPP

        with YoutubeDL(
            {"ffmpeg_location": str(Path(binary("ffmpeg")).parent), "quiet": True, "cachedir": False}
        ) as ydl:
            FFmpegMergerPP(ydl).run(
                {
                    "filepath": str(output),
                    "vcodec": "hevc",
                    "acodec": "aac",
                    "ext": "mkv",
                    "__files_to_merge": [str(video), str(audio)],
                    "requested_formats": [
                        {"vcodec": "hevc", "acodec": "none", "protocol": "https"},
                        {"vcodec": "none", "acodec": "aac", "protocol": "https"},
                    ],
                }
            )
    info = probe(output, "archive_4k", 1)
    assert (info["width"], info["height"], info["video_codec"], info["audio_codec"]) == (
        3840,
        2160,
        "hevc",
        "aac",
    )
