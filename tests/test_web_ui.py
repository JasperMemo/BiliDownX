"""Console contract checks. Browser modules run directly under Node without npm."""

import re
import runpy
import shutil
import subprocess
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from pathlib import Path
from threading import Thread

import pytest

ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / "web"
SCRIPTS = sorted((WEB / "js").glob("*.js"))
NODE = shutil.which("node")


def read(path):
    return path.read_text(encoding="utf8")


def javascript(source):
    if not NODE:
        pytest.skip("Node.js required for ES module checks")
    subprocess.run(
        [NODE, "--input-type=module"],
        input='import assert from "node:assert/strict";\n' + source,
        text=True,
        encoding="utf8",
        cwd=WEB,
        timeout=20,
        check=True,
    )


def test_console_surface_and_theme():
    html = read(WEB / "index.html")
    code = "\n".join(map(read, SCRIPTS))
    nav = html.split("<nav ", 1)[1].split("</nav>", 1)[0]
    assert re.findall(r'<a href="#(\w+)"', nav) == ["workspace", "jobs", "library", "settings"]
    assert not re.search(r"订阅|自动更新|CDP|chrome://|https?://cdn", html + code, re.IGNORECASE)
    assert html.index("/assets/brand/brand.css") < html.index("/static/styles/console.css")
    styles = read(WEB / "styles/console.css")
    assert "prefers-color-scheme: dark" in styles
    for theme in ("light", "dark"):
        assert f'[data-theme="{theme}"]' in styles
    assert re.findall(r'localStorage\.\w+\("([^"]+)"', code) == ["kilidown-theme"] * 2
    assert "sessionStorage" not in code
    assert "encodeURIComponent(svg)" in code


def test_demo_static_server_and_imports():
    demo = runpy.run_path(str(WEB / "demo.py"))
    html = read(WEB / "index.html")
    references = set(re.findall(r'(?:href|src)="([^"#]+)"', html))
    for script in SCRIPTS:
        for module in re.findall(r'(?:from |import\()"(\.[^"]+)"', read(script)):
            references.add("/static/" + (script.parent / module).resolve().relative_to(WEB).as_posix())
    references.add("/static/art/coast.svg")
    assert all("/static/js/" + script.name in references for script in SCRIPTS)
    with ThreadingHTTPServer(("127.0.0.1", 0), demo["Demo"]) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            connection = HTTPConnection("127.0.0.1", server.server_port, timeout=5)
            for path in sorted(references | {"/?demo=1"}):
                assert path.startswith(("/static/", "/assets/brand/", "/?"))
                connection.request("GET", path)
                response = connection.getresponse()
                assert response.status == 200, path
                assert response.getheader("Cache-Control") == "no-store"
                if path.endswith((".js", ".mjs")):
                    assert response.headers.get_content_type() in {
                        "text/javascript",
                        "application/javascript",
                    }
                assert response.read() == demo["FILES"][path.split("?")[0]].read_bytes()
            for path in (
                "/static/demo.py",
                "/static/../pyproject.toml",
                "/api/bootstrap",
                "/static/features/basket/basket.test.mjs",
            ):
                connection.request("GET", path)
                response = connection.getresponse()
                assert response.status == 404
                response.read()
            connection.close()
        finally:
            server.shutdown()
            thread.join(timeout=5)


@pytest.mark.parametrize(
    "script", sorted(WEB.rglob("*.js")) + sorted(WEB.rglob("*.mjs")), ids=lambda path: path.name
)
def test_js_syntax(script):
    if not NODE:
        pytest.skip("Node.js required for syntax checks")
    subprocess.run([NODE, "--check", str(script)], timeout=10, check=True)


def test_api_envelopes_and_csrf():
    javascript("""
        import {Client, ApiError} from "./js/api.js";
        const calls = [];
        let offline = false;
        const client = new Client(async (url, init) => {
          calls.push({url, ...init});
          if (offline) throw new TypeError("offline");
          return {status: 200, json: async () => ({ok:true, data:{csrf_token:"fixture"}})};
        });
        await assert.rejects(client.request("/jobs", {}), ApiError);
        assert.equal(calls.length, 0);
        await client.connect();
        assert.equal(calls[0].url, "/api/bootstrap");
        assert.equal(calls[0].headers["X-Kilidown-Token"], undefined);
        for (const path of ["/auth/qr/start", "/auth/qr/poll", "/auth/logout", "/inspect",
            "/jobs", "/jobs/x/pause", "/jobs/x/resume", "/jobs/x/cancel", "/batch/validate",
            "/explore", "/basket/edit", "/basket/preview", "/basket/submit", "/tracks/plan",
            "/library/locate", "/library/repair", "/batch/submit", "/library/verify", "/presets", "/presets/custom"]) {
          const method = path.endsWith("/custom") ? "PUT" : "POST";
          await client.request(path, {sample:true}, method);
          const call = calls.at(-1);
          assert.equal(call.url, "/api" + path);
          assert.equal(call.method, method);
          assert.equal(call.headers["X-Kilidown-Token"], "fixture");
          assert.deepEqual(JSON.parse(call.body), {sample:true});
        }
        client.cooling = () => true;
        await assert.rejects(client.request("/inspect", {}), ApiError);
        await client.request("/batch/validate", {});
        client.cooling = () => false;
        offline = true;
        const before = calls.length;
        await assert.rejects(client.request("/jobs", {}), TypeError);
        assert.equal(calls.length, before + 1);
        assert.equal(client.demo, false);
        for (const status of [200, 401, 403, 500]) {
          const rejected = new Client(async () => ({status, json: async () =>
            ({ok:false, error:{code:"DENIED",message:"denied"}})}));
          await assert.rejects(rejected.connect(), /denied/);
          assert.equal(rejected.demo, false);
        }
        const absent = new Client(async () => ({status:404, json:async () => null}));
        await absent.connect();
        assert.equal(absent.demo, true);
    """)


def test_routes_in_browser_modules():
    code = "\n".join(read(p) for p in SCRIPTS if p.name != "mock.js")
    for path in (
        "/bootstrap",
        "/health",
        "/auth/status",
        "/auth/qr/start",
        "/auth/qr/poll",
        "/auth/logout",
        "/inspect",
        "/jobs?",
        "/jobs/",
        "/events",
        "/batch/validate",
        "/batch/submit",
        "/presets",
        "/library?",
        "/library/verify",
        "/settings",
    ):
        assert path in code
    for action in ("pause", "resume", "cancel"):
        assert f'data-action="{action}"' in code
    assert "detail=assets" in code
    assert "setTimeout(load" in code


def test_events_and_disconnect():
    javascript("""
        import {Client} from "./js/api.js";
        const api = new Client();
        globalThis.EventSource = undefined;
        assert.equal(api.watch("a"), null);
        globalThis.EventSource = class {
          constructor(url) { this.url = url; }
          addEventListener(name, callback) { this[name] = callback; }
          close() { this.closed = true; }
        };
        let value, done = 0, lost = 0;
        const watch = () => api.watch("x/y", data => value = data, () => done++, () => lost++);
        const stream = watch();
        assert.equal(stream.url, "/api/jobs/x%2Fy/events");
        stream.progress({data:JSON.stringify({ok:true,data:{progress_percent:25}})});
        assert.equal(value.progress_percent,25);
        stream.done();
        assert.ok(stream.closed);
        assert.equal(done,1);
        const broken = watch();
        broken.onerror();
        assert.ok(broken.closed);
        assert.equal(lost,1);
    """)


def test_selection_template_and_risk():
    javascript("""
        import {parseParts, preview, validatePreset, riskUntil, active} from "./js/model.js";
        assert.deepEqual(parseParts("1,3-5,4", 5), [1,3,4,5]);
        assert.equal(parseParts("all"), "all");
        for (const value of ["", "0", "4-2", "6", "1-1001"]) {
          assert.throws(() => parseParts(value, 5));
        }
        assert.ok(active("retry_wait") && !active("paused"));
        assert.match(preview("{year}/{title}"), /^2026\\//);
        for (const path of ["a//b","../file","D:/x","NUL.txt","{unknown}","a/b/c/d/e/f/g"]) {
          assert.throws(() => preview(path));
        }
        assert.throws(() => validatePreset("archive_4k", "{title}"));
        assert.throws(() => validatePreset("Bad", "{title}"));
        assert.ok(riskUntil({code:"RISK_CONTROL_352"}, 400, 1000) > 1000);
        assert.ok(riskUntil({}, 412, 1000) > 1000);
        assert.equal(riskUntil({cooldown_until:123}, 200, 1000), 123000);
    """)


def test_demo_replay():
    javascript("""
        import {Client} from "./js/api.js";
        const client = new Client(() => assert.fail("demo must stay offline"));
        await client.connect(true);
        const request = client.request.bind(client);
        assert.equal((await request("/health")).status,"ok");
        assert.ok((await request("/settings")).roots.default);
        const qr = await request("/auth/qr/start",{});
        assert.match(qr.svg, /^<svg/);
        for (const state of ["waiting","scanned","success"]) {
          assert.equal((await request("/auth/qr/poll",{qrcode_key:qr.qrcode_key})).status,state);
        }
        assert.ok((await request("/auth/status")).logged_in);
        await request("/auth/logout",{});
        assert.ok(!(await request("/auth/status")).logged_in);
        const input = "BV1xx411c7mD";
        assert.ok((await request("/inspect",{input})).available_qualities.includes(120));
        await assert.rejects(request("/inspect", {input:"?"}));
        const count = async () => (await request("/jobs")).total;
        const initial = await count();
        await request("/jobs",{inputs:[input],dry_run:true});
        assert.equal(await count(),initial);
        for (const [format,content] of [["json",JSON.stringify({items:[input]})],
          ["jsonl",JSON.stringify({input})],["yaml","items:\\n  - " + input]]) {
          const data = await request("/batch/validate",{format,content});
          assert.equal(data.accepted_inputs,1);
        }
        const manifest = items => ({format:"json",content:JSON.stringify({items})});
        await assert.rejects(request("/batch/validate", manifest(Array(501).fill(input))));
        const job = await request("/batch/submit",manifest([input]));
        assert.equal(await count(),initial+1);
        const path = "/jobs/" + job.job_id;
        assert.equal((await request(path+"?detail=assets&limit=2&cursor=0")).next_cursor,2);
        for (const [action,state] of [["pause","paused"],["resume","running"],["cancel","cancelled"]]) {
          assert.equal((await request(path+"/"+action,{})).status,state);
        }
        const preset = {name:"sample",base:"archive_4k",naming_template:"{title}"};
        await request("/presets",preset);
        await request("/presets/sample",{...preset,engine:"yt_dlp"},"PUT");
        assert.equal((await request("/presets")).presets.at(-1).engine,"yt_dlp");
        assert.ok((await request("/library")).entries.length);
        assert.equal((await request("/library/verify",{deep:true})).missing,1);
        assert.ok((await request("/library/verify",{incremental:true})).skipped);
    """)
