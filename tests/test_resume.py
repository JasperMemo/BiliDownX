"""No account or external media. Verify native resume against a loopback fixture."""

import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest


@pytest.mark.parametrize("engine", ["yutto", "yt_dlp"])
async def test_resume_uses_correct_offset(tmp_path, engine):
    data = bytes(range(256)) * 4096
    prefix = 524288
    offsets = []

    class Source(BaseHTTPRequestHandler):
        def do_GET(self):
            bounds = self.headers.get("Range", "bytes=0-")[6:].split("-")
            start = int(bounds[0])
            end = int(bounds[1]) if bounds[1] else len(data) - 1
            offsets.append(start)
            body = data[start : end + 1]
            self.send_response(206 if "Range" in self.headers else 200)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Content-Range", f"bytes {start}-{end}/{len(data)}")
            self.end_headers()
            self.wfile.write(body)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Source)
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
    thread.start()
    try:
        url = f"http://127.0.0.1:{server.server_port}/fixture"
        target = tmp_path / "media_video.m4s"
        if engine == "yutto":
            from yutto._native import wait_for_transfer
            from yutto.utils.fetcher import create_client

            target.write_bytes(data[:prefix])
            async with create_client(trust_env=False, verify=True, timeout=3) as session:
                handle = session.start_transfer([url], target, len(data), overwrite=False, workers=1)
                await wait_for_transfer(handle)
        else:
            from yt_dlp import YoutubeDL
            from yt_dlp.downloader.http import HttpFD

            target.with_suffix(".m4s.part").write_bytes(data[:prefix])
            with YoutubeDL(
                {
                    "quiet": True,
                    "proxy": "",
                    "cachedir": False,
                    "continuedl": True,
                    "retries": 0,
                    "socket_timeout": 3,
                }
            ) as dl:
                assert HttpFD(dl, dl.params).real_download(
                    str(target), {"url": url, "http_headers": {}, "ext": "m4s"}
                )
        assert offsets and min(offsets) == prefix
        assert target.read_bytes() == data
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
