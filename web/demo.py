"""Run with python -B web/demo.py for a loopback-only, read-only demonstration."""

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

WEB = Path(__file__).resolve().parent
BRAND = WEB.parent / "assets" / "brand"
TYPES = {
    ".html": "text/html; charset=utf-8",
    ".mjs": "text/javascript; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".ico": "image/x-icon",
}
FILES = {"/": WEB / "index.html"}
for module in (
    "features/explore/navigation.mjs",
    "features/basket/basket.js",
    "features/relocate/relocate.js",
    "features/repair/repair.js",
    "features/tracks/tracks.mjs",
):
    FILES["/static/" + module] = WEB / module
for prefix, directory in (("/static/", WEB), ("/assets/brand/", BRAND)):
    FILES.update(
        (prefix + path.relative_to(directory).as_posix(), path)
        for path in directory.rglob("*")
        if path.suffix in TYPES
        and "features" not in path.relative_to(directory).parts
        and path.resolve().is_relative_to(directory)
    )


class Demo(BaseHTTPRequestHandler):
    def do_GET(self):
        target = FILES.get(urlsplit(self.path).path)
        if not target:
            self.send_error(404)
            return
        content = target.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", TYPES[target.suffix])
        self.send_header("Content-Length", str(len(content)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(content)


if __name__ == "__main__":
    with ThreadingHTTPServer(("127.0.0.1", 0), Demo) as httpd:
        print(f"http://127.0.0.1:{httpd.server_port}/?demo=1", flush=True)
        try:
            httpd.serve_forever()
        except KeyboardInterrupt:
            pass
