"""S1 production staging, WebView boundaries and transport regressions."""

import hashlib
import json
import os
import re
import runpy
import shutil
import subprocess
import tomllib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
TAURI = ROOT / "desktop/src-tauri"
stage_ui = runpy.run_path(str(ROOT / "desktop/stage_ui.py"))["stage_ui"]


def read(path):
    return path.read_text(encoding="utf-8")


def test_stage_complete_and_reproducible(tmp_path):
    output = tmp_path / "ui"
    result = stage_ui(output)
    assert json.loads(read(output / "manifest.json")) == result == stage_ui(output)
    hashes = result["sha256"]
    expected = {"index.html"}
    web = ROOT / "web"
    for folder in ["js", "styles", "art", "features"]:
        for path in (web / folder).rglob("*"):
            if path.is_file() and path.name != "mock.js" and ".test." not in path.name:
                expected.add("static/" + path.relative_to(web).as_posix())
    expected.update(re.findall(r'/((?:assets/brand/)[^"]+)', read(web / "index.html")))
    assert set(hashes) == expected
    assert {p.relative_to(output).as_posix() for p in output.rglob("*") if p.is_file()} == expected | {
        "manifest.json"
    }
    for name in expected:
        source = ROOT / name if name.startswith("assets/") else web / name.removeprefix("static/")
        assert (output / name).read_bytes() == source.read_bytes()
        assert hashes[name] == hashlib.sha256(source.read_bytes()).hexdigest()


def test_stage_feature_boundaries_and_failed_rebuild(tmp_path):
    source = tmp_path / "source"
    shutil.copytree(ROOT / "web", source / "web")
    shutil.copytree(ROOT / "assets/brand", source / "assets/brand")
    module = source / "web/features/extra"
    module.mkdir()
    for name in ["panel.mjs", "demo.js", "mock.js", "x.test.js", "state.db", "server.py", "user.json"]:
        (module / name).write_text("fixture", encoding="utf-8")
    output = tmp_path / "preview"
    hashes = stage_ui(output, source)["sha256"]
    assert [k for k in hashes if "/extra/" in k] == ["static/features/extra/panel.mjs"]
    (module / "panel.mjs").unlink()
    stage_ui(output, source)
    assert not (output / "static/features/extra/panel.mjs").exists()
    (source / "assets/brand/icon.svg").unlink()
    with pytest.raises(ValueError):
        stage_ui(output, source)
    assert (output / "assets/brand/icon.svg").is_file()


def test_stage_rejects_system_drive_before_writing(tmp_path, monkeypatch):
    if os.name == "nt":
        assert tmp_path.resolve().drive.upper() != "C:"

    def unexpected(*args, **kwargs):
        pytest.fail("attempted filesystem mutation")

    monkeypatch.setattr(Path, "mkdir", unexpected)
    monkeypatch.setattr(Path, "write_bytes", unexpected)
    for target in [r"C:\unsafe", r"c:/unsafe", r"\\server\share\unsafe", r"\\?\C:\unsafe"]:
        with pytest.raises(ValueError):
            stage_ui(target)


def test_local_webview_only():
    config = json.loads(read(TAURI / "tauri.conf.json"))
    capability = json.loads(read(TAURI / "capabilities/default.json"))
    assert config["build"] == {"frontendDist": "../../.kilidown-tmp/desktop-ui"}
    assert config["app"]["windows"] == []
    assert capability["windows"] == ["main"]
    assert capability["permissions"] == [] and "remote" not in capability
    csp = config["app"]["security"]["csp"]
    rules = {name: values for name, *values in (part.split() for part in csp.split(";"))}
    for name in ("default-src", "frame-src", "base-uri", "form-action", "object-src"):
        assert rules[name] == ["'none'"]
    assert rules["script-src"] == rules["style-src"] == ["'self'"]
    assert rules["connect-src"] == ["'self'", "ipc:", "http://ipc.localhost"]
    assert rules["img-src"] == ["'self'", "data:"]
    deps = tomllib.loads(read(TAURI / "Cargo.toml"))["dependencies"]
    assert "devtools" not in deps["tauri"]["features"]
    assert not any("shell" in name for name in deps)


def test_host_and_bridge_contract():
    main = read(TAURI / "src/main.rs")
    bridge = read(TAURI / "src/bridge.rs")
    storage = read(TAURI / "src/storage.rs")
    for term in [
        "try_lock_exclusive",
        "GetDriveTypeW",
        "GetVolumeInformationW",
        "NTFS",
        "GetVolumeNameForVolumeMountPointW",
        "WEBVIEW2_USER_DATA_FOLDER",
        "TEMP",
        "KILIDOWN_HOME",
    ]:
        assert term in storage
    for term in [
        "Stdio::piped()",
        "ready.pid != process.0.id()",
        "ready.instance != instance",
        "ready.v != 1",
        "ready.port == 0",
        "rand::random::<[u8; 32]>()",
        '"/health"',
        "Duration::from_secs(3)",
        "Duration::from_secs(10)",
        "self.0.kill()",
        'b"stop\\n"',
        ".devtools(false)",
        ".on_navigation(bridge::local)",
        "NewWindowResponse::Deny",
        "继续已提交任务",
        "暂停后退出",
        "返回",
        "background_guarantee",
    ]:
        assert term in main + bridge
    assert main.index("storage::prepare()") < main.index("tauri::Builder::default()")
    for term in [
        "127.0.0.1:{port}",
        ".no_proxy()",
        "Policy::none()",
        "retry::never()",
        "X-Kilidown-Session",
        "X-Kilidown-Token",
        'header("Origin"',
        'window.label() != "main"',
        'fields.remove("csrf_token")',
        'fields.remove("token")',
        "strip_tokens(&mut reply)",
        "bootstrap",
        "health",
        "auth",
        "inspect",
        "jobs",
        "retry_failed",
        "batch",
        "presets",
        "library",
        "settings",
        "identifier(id)",
        "return Err(DENIED)",
        "unwatch",
    ]:
        assert term in bridge
    assert not re.search(
        r"taskkill|killall|pkill|TerminateJobObject|[a-f0-9]{64}", main + bridge, re.IGNORECASE
    )
    assert not re.search(r"\.(?:arg|env)\([^)]*secret", main + bridge)
    assert bridge.index("strip_tokens(&mut reply)") < bridge.index("Ok(Reply {")


def test_node_transport():
    subprocess.run(
        ["node", "--input-type=module"],
        cwd=ROOT / "web",
        input=r"""
        import assert from "node:assert/strict";
        import { Client, ApiError } from "./js/api.js";
        const success = data => ({status:200, reply:{ok:true, data}});
        let calls = [], fetches = 0;
        const fetch = async (path, init) => {
          fetches++;
          if (path === "/api/bootstrap") return {status:200, json:async()=>({ok:true,data:{csrf_token:"csrf"}})};
          assert.equal(init.headers["X-Kilidown-Token"], "csrf");
          return {status:200, json:async()=>({ok:true,data:{accepted:true}})};
        };
        for (const err of [new TypeError(), new DOMException("", "TimeoutError"), 404]) {
          globalThis.__TAURI_INTERNALS__ = {invoke: async (name, args) => {
            calls.push([name,args]);
            if (err === 404) return {status:404,reply:{ok:false,error:{code:"NOT_FOUND"}}};
            throw err;
          }};
          const client = new Client(fetch);
          for (const force of [false, true]) {
            await assert.rejects(client.connect(force), e => e instanceof ApiError && /重新连接/.test(e.message));
            assert.equal(client.demo, false);
          }
        }
        assert.equal(calls.length, 6);
        assert.ok(calls.every(([name,args]) => name === "api_request" && args.path === "/bootstrap"));
        let writes = 0, received = 0, cancelled = 0, events;
        globalThis.__TAURI__ = {core: {Channel:class {}, invoke:async (name,args) => {
          if(name === "watch") { events = args.events; return; }
          if(name === "unwatch") { cancelled++; return; }
          assert.equal(name, "api_request");
          if(args.path === "/bootstrap") return success({version:"1"});
          assert.deepEqual(args,{path:"/jobs",method:"POST",body:{dry_run:true}});
          writes++;
          throw Error("lost response");
        }}};
        const client = new Client(fetch);
        await client.connect();
        await assert.rejects(client.request("/jobs",{dry_run:true}), /重新连接/);
        await client.connect();
        assert.equal(writes,1);
        const stream = client.watch("abc",()=>received++,assert.fail,assert.fail);
        events.onmessage({ok:true,data:{}});
        stream.close();
        stream.close();
        events.onmessage({ok:true,data:{}});
        assert.equal(received,1);
        assert.equal(cancelled,1);
        assert.equal(fetches,0);
        delete globalThis.__TAURI__;
        delete globalThis.__TAURI_INTERNALS__;
        const browser = new Client(fetch);
        await browser.connect();
        assert.equal((await browser.request("/jobs",{})).accepted,true);
        assert.equal(fetches,2);
        const demo = new Client(async()=>{throw new TypeError()});
        await demo.connect();
        assert.equal(demo.demo,true);
        """,
        encoding="utf-8",
        check=True,
        timeout=20,
    )
