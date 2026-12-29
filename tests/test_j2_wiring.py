"""J2 console interactions against the production routes and the WebView transport."""

import runpy
import socket
import time
from threading import Thread

import uvicorn
from test_web_ui import ROOT, WEB, javascript

from kilidown.entrypoints.web import create_app

FEATURES = [
    "features/explore/navigation.mjs",
    "features/basket/basket.js",
    "features/relocate/relocate.js",
    "features/repair/repair.js",
    "features/tracks/tracks.mjs",
]


def test_static_features(tmp_path):
    demo = runpy.run_path(str(WEB / "demo.py"))
    stage = runpy.run_path(str(ROOT / "desktop/stage_ui.py"))
    output = tmp_path / "ui"
    manifest = stage["stage_ui"](output)["sha256"]
    for module in FEATURES:
        assert module in stage["STATIC"]
        asset = "static/" + module
        assert asset in manifest
        assert (output / asset).read_bytes() == demo["FILES"]["/" + asset].read_bytes()
    assert not any(".test." in path for path in [*manifest, *demo["FILES"]])


def test_loopback(client, store, monkeypatch):
    """Use a real browser-style fetch transport with a local-only server and no upstream."""

    def unexpected_remote():
        raise AssertionError("unexpected remote request")

    monkeypatch.setattr(client, "remote", unexpected_remote)
    config = uvicorn.Config(create_app(client, ROOT), log_level="error", ws="none", lifespan="off")
    server = uvicorn.Server(config)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        thread = Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        thread.start()
        try:
            deadline = time.monotonic() + 5
            while not server.started and thread.is_alive() and time.monotonic() < deadline:
                time.sleep(0.01)
            assert server.started
            javascript(
                f'const origin = "http://127.0.0.1:{port}", modules = {FEATURES!r};\n'
                + """
                import {Client} from "./js/api.js";
                for (const name of modules) {
                  const response = await fetch(origin + "/static/" + name);
                  assert.equal(response.status, 200);
                  assert.match(response.headers.get("content-type"), /^(text|application)\\/javascript/);
                  assert.ok((await response.text()).includes("export "));
                }
                const client = new Client((url, init) => fetch(origin + url, init));
                await client.connect();
                assert.equal(client.demo, false);
                const initial = await client.basket();
                const item = {ref:"BV1xx411c7mD", p:3, source:{kind:"up",mid:42}};
                const change = {revision:initial.revision, action:"add", items:[item]};
                const updated = await client.basketEdit(change);
                await assert.rejects(client.basketEdit(change), err => err.status === 409);
                const saved = updated.selections[0];
                const empty = await client.basketEdit({revision:updated.revision,
                  action:"remove_source", source:saved.source, item:saved});
                assert.equal(empty.selections.length, 0);
                const restored = await client.basketEdit({revision:empty.revision, action:"undo"});
                assert.deepEqual(restored.selections, updated.selections);
                """
            )
        finally:
            server.should_exit = True
            thread.join(timeout=5)
    assert not thread.is_alive()
    assert not store.recent()


def test_desktop_routes_and_cooling():
    javascript("""
        import { Client } from "./js/api.js";
        const calls = [];
        let disconnected = false;
        globalThis.__TAURI_INTERNALS__ = {invoke:async (name, args) => {
          assert.equal(name,"api_request");
          if (disconnected) throw Error();
          calls.push(args);
          return {status:200, reply:{ok:true,data:{}}};
        }};
        const client = new Client(() => assert.fail("unexpected browser request"));
        await client.connect(true);
        for (const [method, path] of Object.entries({explore:"/explore", basket:"/basket",
          basketEdit:"/basket/edit", basketPreview:"/basket/preview", basketSubmit:"/basket/submit",
          libraryLocate:"/library/locate", libraryRepair:"/library/repair", tracksPlan:"/tracks/plan"})) {
          const read = method === "basket";
          const body = read ? null : {revision:3};
          await client[method](body);
          assert.deepEqual(calls.at(-1), {path, method:read ? "GET":"POST", body});
        }
        const before = calls.length;
        client.cooling = () => true;
        await assert.rejects(client.explore({mid:42, page:2}), /冷却/);
        await assert.rejects(client.basketPreview({revision:1}), /冷却/);
        await assert.rejects(client.basketSubmit({revision:1}), /冷却/);
        assert.equal(calls.length,before);
        await client.basket();
        await client.explore({mid:42, view_id:"cached", keyword:"x"});
        disconnected = true;
        await assert.rejects(client.connect(true), /重新连接/);
        await assert.rejects(client.libraryRepair({archive_id:"a"}), /重新连接/);
        assert.equal(client.demo,false);
    """)


# Only the DOM methods used by the production event handlers. No npm runtime dependency.
DOM = """
    const nodes = new Map(), created = [];
    const doc = {
      querySelector: node, querySelectorAll: () => [],
      createElement(tag) {
        const el = make();
        el.tag = tag;
        created.push(el);
        return el;
      },
    };
    function make() {
      return {ownerDocument:doc, querySelector:node, querySelectorAll:() => [],
        append(){}, replaceChildren(){}, setAttribute(){}, toggleAttribute(){},
        addEventListener(event, handler){this[event] = handler},
        showModal(){this.open = true}, close(){this.open = false},
        classList:{toggle(){}}, focus(){doc.activeElement=this}, scrollTop:0, value:""};
    }
    function node(name) {
      if (!nodes.has(name)) nodes.set(name, make());
      return nodes.get(name);
    }
    globalThis.document = doc;
    const event = {preventDefault(){}};
    const tick = () => new Promise(resolve => setImmediate(resolve));
    const latest = text => created.findLast(el => el.textContent === text);
"""


def test_browse_history_and_stage_without_jobs():
    javascript(
        DOM
        + """
        import {exploreWorkspace} from "./js/workspace.js";
        import {Client} from "./js/api.js";
        const client = new Client(() => assert.fail("unexpected request"));
        await client.connect(true);
        const requests = [];
        const root = node("#explore");
        const box = {dataset:{row:"0"},checked:true};
        const episode = {dataset:{open:"6"}};
        const leaf = {dataset:{inspect:"0"}};
        root.querySelectorAll = s => ({"[data-row]":[box], "[data-open]":[episode],
          "[data-inspect]":[leaf]})[s] || [];
        const before = (await client.request("/jobs")).total;
        let items, inspected;
        exploreWorkspace({explore(body) {
          requests.push(body);
          return client.explore(body);
        }}, values => items = values, ref => inspected = ref);
        node("#source").value = "https://www.bilibili.com/video/BV1xx411c7mD?p=3";
        await node("#browse").onclick();
        assert.match(root.innerHTML,/当前 P3/);
        box.dataset.row = "2";
        box.onchange();
        await episode.onclick();
        await node("#same-up").onclick();
        globalThis.FormData = class { constructor(){return [["keyword","山"]]} };
        await node("form").onsubmit(event);
        box.dataset.row = "0";
        box.onchange();
        await node("#more-up").onclick();
        assert.equal(requests.at(-1).mid,42);
        assert.equal(requests.at(-1).page,2);
        assert.equal(requests.at(-1).view_id,"1");
        assert.equal(requests.at(-1).keyword,"山");
        node(".scroll").scrollTop = 80;
        node("#back").onclick();
        node("#back").onclick();
        assert.match(root.innerHTML,/当前 P3/);
        node("#stage-selected").onclick();
        assert.equal(items[0].p,3);
        node("#forward").onclick();
        node("#forward").onclick();
        assert.equal(node(".scroll").scrollTop,80);
        assert.match(root.innerHTML,/已载入 2 页/);
        assert.match(root.innerHTML,/value="山"/);
        assert.equal(requests.length,5);
        node("#stage-selected").onclick();
        assert.equal(items[0].source.mid,42);
        assert.equal(inspected,undefined);
        leaf.onclick();
        assert.equal(inspected,items[0].ref);
        assert.equal((await client.basket()).selections.length,0);
        assert.equal((await client.request("/jobs")).total,before);
        """
    )


def test_drawer_conflict_clear_undo_and_single_submit():
    javascript(
        DOM
        + """
        import {basketDrawer} from "./js/workspace.js";
        import {Client} from "./js/api.js";
        const api = new Client(() => assert.fail("unexpected request"));
        await api.connect(true);
        const before = (await api.request("/jobs")).total;
        const receipts = [];
        const stage = basketDrawer(api, receipt => receipts.push(receipt));
        const first = {ref:"BV1xx411c7mD", p:3, source:{kind:"parts"}};
        const second = {ref:"BV1xx411c7mE", p:1, source:{kind:"up",mid:42}};
        await stage([first,second]);
        assert.equal((await api.request("/jobs")).total,before);
        const preview = node("#basket-preview"), submit = node("#basket-submit");
        await api.basketEdit({action:"remove_source",source:first.source,revision:1});
        await preview.onclick();
        assert.ok(submit.disabled && latest("刷新草稿"));
        latest("刷新草稿").click();
        await tick();
        assert.equal(latest("清空").disabled,false);
        await stage([first]);
        globalThis.confirm = message => {
          assert.match(message,/2 个来源.*2 条.*撤销仅限本页/);
          return true;
        };
        latest("清空").click();
        latest("清空").click();
        await tick();
        assert.equal((await api.basket()).selections.length,0);
        latest("撤销").click();
        await tick();
        assert.deepEqual((await api.basket()).selections,[second, first]);
        await preview.onclick();
        assert.equal(submit.disabled,false);
        latest("仅未完成").click();
        latest("全选全部筛选结果").click();
        assert.ok(latest("暂存篮 · 已选 1 / 2"));
        latest("反选筛选结果").click();
        assert.ok(latest("暂存篮 · 已选 0 / 2"));
        let attempts = [];
        const send = api.basketSubmit.bind(api);
        api.basketSubmit = body => {
          attempts.push(body);
          if (attempts.length === 1) throw Object.assign(Error(), {status:429});
          return send(body);
        };
        await submit.onclick();
        assert.match(node(".feedback").textContent,/冷却/);
        await Promise.all([submit.onclick(),submit.onclick()]);
        assert.equal(attempts.length,2);
        assert.deepEqual(attempts[0],attempts[1]);
        assert.deepEqual(Object.keys(attempts[0]).sort(),["idempotency_key","plan_digest","revision"]);
        assert.equal(receipts.length,1);
        assert.equal((await api.request("/jobs")).total,before+1);
        """
    )


def test_repair_confirm_only_echoes_plan_identifiers():
    javascript(
        DOM
        + """
        import {library} from "./js/archive.js";
        const calls = [];
        const api = {
          request:async () => ({entries:[], total:0}),
          libraryRepair:async body => {
            calls.push(body);
            return {...body, plan_digest:"abc", primary_verified:true, items:[
              {kind:"cover",format:"jpg",expected:true,can_repair:true,action:"fetch_remote"}
            ]};
          },
        };
        const stop = library({api});
        const button = {...make(),dataset:{repair:"archive"},nextElementSibling:make()};
        await node(".list").onclick({target:{closest:() => button}});
        assert.deepEqual(calls,[{archive_id:"archive"}]);
        const confirm = latest("确认补齐 1 项附件");
        globalThis.setTimeout = () => 0;
        await Promise.all([confirm.click(),confirm.click()]);
        assert.deepEqual(calls.slice(1),[{archive_id:"archive",plan_digest:"abc"}]);
        stop();
        """
    )


def test_tracks_explicit_plan_only():
    javascript(
        DOM
        + """
        import {bindEncoding} from "./js/workspace.js";
        const calls = [];
        const panel = make(), download = {elements:{engine:{value:"yt_dlp"}}};
        const data = {bvid:"BV1xx411c7mD", cid:42, tracks:[
          {type:"video",codecs:"avc1",height:1080}, {type:"audio",id:30280,codecs:"mp4a"},
        ]};
        const field = name => node('[name="'+name+'"]');
        field("support").parentElement = make();
        node("details").insertAdjacentHTML = () => {};
        for (const [name, codec] of [["video","AVC"],["audio","AAC"]]) {
          field(name).options = [{dataset:{}},{dataset:{codec}}];
          field(name).selectedOptions = [field(name).options[0]];
        }
        bindEncoding(panel,data,{tracksPlan:async body => {
          calls.push(body);
          return {video:{codec:"AVC"}};
        }},download);
        for (const purpose of ["play","source","space"]) {
          field("purpose").value = purpose;
          field("purpose").change();
        }
        for (const [index,name] of ["video","audio"].entries()) {
          field(name).value = String(index);
          field(name).selectedOptions = [field(name).options[1]];
          field(name).change();
        }
        assert.equal(calls.length,0);
        await node("#track-check").onclick();
        assert.deepEqual(calls,[{bvid:data.bvid,cid:42,engine:"yt_dlp",
          constraints:{codec:"AVC",height:1080,audio_codec:"AAC",audio_id:30280}}]);
        let finish;
        bindEncoding(panel,data,{tracksPlan:() => new Promise(resolve => finish = resolve)},download);
        const pending = node("#track-check").onclick();
        download.onchange();
        finish({video:{codec:"HEVC"}});
        await pending;
        assert.equal(node("#track-result").textContent,"");
        """
    )


def test_inspect_stage_and_immediate_download_are_independent():
    javascript(
        DOM
        + """
        import {workspace,bindEncoding} from "./js/workspace.js";
        import {presets} from "./js/model.js";
        const requests = [], changes = [];
        const api = {
          request:async (path,body) => {
            requests.push({path,body});
            if (path === "/inspect") return {bvid:"BV1xx411c7mD",p_index:3,
              inspected_part:{page:3,cid:1337,explicit:true}, title:"Test"};
            return {job_id:"job"};
          },
          basket:async () => ({revision:0,selections:[]}),
          basketEdit:async body => {
            changes.push(body);
            return {revision:1,selections:body.items};
          },
        };
        const download = node("#download");
        download.elements = new Proxy({}, {get:(_,name) => name === "audio_format" ? null : node(name)});
        for (const selector of ["#range","#encoding","img"]) nodes.set(selector,null);
        node("#result").insertAdjacentHTML = () => {};
        globalThis.setTimeout = () => 0;
        const shown = [];
        const catalog = presets.map(p => ({...p,mode:"video",quality:80,container:"mp4",codec:"AVC"}));
        workspace({api,presets:catalog,defaultPreset:"archive_1080p",show:name=>shown.push(name)});
        node("preset").value = "archive_1080p";
        node("engine").value = "yt_dlp";
        const input = "BV1xx411c7mD?p=3";
        node("#source").value = input;
        await node("#inspect").onsubmit(event);
        download.oninput();
        const video = node('[name="video"]');
        video.value = "0";
        video.options = video.selectedOptions = [{dataset:{codec:"HEVC"}}];
        node('[name="support"]').parentElement = make();
        node("details").insertAdjacentHTML = () => {};
        const plans = [];
        api.tracksPlan = async body => {
          plans.push(body);
          return {video:{codec:body.constraints.codec}};
        };
        bindEncoding(make(),{bvid:"BV1xx411c7mD",cid:42,
          tracks:[{type:"video",codecs:"hev1"}]},api,download);
        assert.equal(plans.length,0);
        await node("#track-check").onclick();
        assert.equal(plans.length,1);
        assert.match(node("#track-result").textContent,/仅核验组合.*HEVC/);
        const summary = node("#download-summary").textContent;
        assert.match(summary,/archive_1080p.*yt-dlp.*1080P.*MP4.*AVC/);
        assert.match(summary,/手选轨道仅用于检查/);
        assert.doesNotMatch(summary,/HEVC/);
        assert.equal(changes.length,0);
        assert.equal(requests.length,1);
        await node("#stage").onclick();
        assert.equal(changes[0].action,"add");
        assert.match(node("#basket-summary").textContent,/archive_1080p.*yt-dlp.*MP4.*AVC/);
        assert.equal(changes[0].items[0].overrides.preset,"archive_1080p");
        assert.equal(changes[0].items[0].p,3);
        assert.equal(changes[0].items[0].ref,"BV1xx411c7mD");
        assert.equal(requests.length,1);
        node("#basket").close();
        const go = {...make(),value:"go"};
        await download.onsubmit({...event,submitter:go});
        assert.deepEqual(requests.map(r=>r.path),["/inspect","/jobs"]);
        assert.deepEqual(requests[1].body.inputs,[input]);
        assert.equal(requests[1].body.dry_run,false);
        assert.equal(requests[1].body.preset,"archive_1080p");
        assert.equal(requests[1].body.engine,"yt_dlp");
        assert.doesNotMatch(JSON.stringify(requests[1].body),/HEVC|tracks|constraints/);
        assert.equal(changes.length,1);
        assert.deepEqual(shown,["jobs"]);
        """
    )


def test_basket_summary_uses_effective_policies_and_invalidates_late_preview():
    javascript(
        DOM
        + """
        import {basketDrawer} from "./js/workspace.js";
        const app = {defaultPreset:"default_video", presets:[
          {preset_id:"default_video",engine:"yt_dlp",quality:80,container:"mp4"},
          {preset_id:"music",mode:"audio_only",format:{audio_codec:"aac"},engine:"yutto"},
        ]};
        let finish;
        const api = {
          basket:async () => ({revision:3,defaults:{preset:"music"},selections:[
            {ref:"av1",source:{kind:"single"},overrides:{preset:null,format:{audio_codec:"mp3"}}},
            {ref:"av2",source:{kind:"single"},overrides:{preset:"default_video",engine:"yutto"}},
            {ref:"av3",source:{kind:"single"},overrides:{preset:"default_video",engine:"yutto"}},
          ]}),
          basketPreview:() => new Promise(resolve => finish = resolve),
          basketSubmit:() => assert.fail("stale preview"),
        };
        const stage = basketDrawer(api,assert.fail,app);
        await node("#open-basket").onclick();
        const summary = node("#basket-summary").textContent;
        assert.match(summary,/1 条 · music · yutto · MP3 转码/);
        assert.match(summary,/2 条 · default_video · yutto · 1080P · MP4 · 视频编码 自动/);
        const pending = node("#basket-preview").onclick();
        app.presets[0].container = "mkv";
        stage.invalidatePreview();
        finish({revision:3,plan_digest:"old",targets:[{ref:"av1"}],counts:{},unresolved:[]});
        await pending;
        assert.match(node("#basket-summary").textContent,/MKV/);
        assert.equal(node("#basket-report").innerHTML,"");
        assert.ok(node("#basket-submit").disabled);
        await node("#basket-submit").onclick();
        """
    )


def test_clear_conflict_refresh_preserves_concurrent_add_and_only_undoes_acknowledged_rows():
    javascript(
        DOM
        + """
        import {basketDrawer} from "./js/workspace.js";
        const item = (ref,mid) => ({ref,source:{kind:"up",mid}});
        const first = [item("av1",1),item("av4",1)];
        const second = item("av2",2), third = item("av3",3), concurrent = item("av5",4);
        let basket = {revision:10,selections:[first[0],second,third,first[1]]};
        const writes = [];
        let reads = 0, confirmations = 0, allow = false;
        globalThis.confirm = message => {
          confirmations++;
          assert.match(message,/3 个来源.*4 条.*撤销仅限本页/);
          return allow;
        };
        basketDrawer({
          basket:async () => { reads++; return structuredClone(basket) },
          basketEdit:async body => {
            writes.push(body);
            if (body.action === "add") {
              assert.equal(body.revision,12);
              assert.deepEqual(body.items,first);
              basket = {revision:13,selections:[...basket.selections,...body.items]};
              return structuredClone(basket);
            }
            assert.equal(body.action,"remove_source");
            if (body.source.mid === 1) {
              basket = {revision:11,selections:[second,third]};
              return structuredClone(basket);
            }
            assert.equal(body.source.mid,2);
            basket = {revision:12,selections:[second,third,concurrent],previous:null};
            throw Object.assign(Error("revision"),{status:409});
          },
        },assert.fail);
        await node("#open-basket").onclick();
        latest("清空").click();
        await tick();
        assert.equal(writes.length,0);
        assert.equal(reads,1);
        allow = true;
        const clear = latest("清空");
        clear.click();
        clear.click();
        await tick();
        assert.equal(confirmations,2);
        assert.equal(reads,2);
        assert.deepEqual(writes.map(b => [b.revision,b.source.mid]),[[10,1],[11,2]]);
        assert.match(node(".feedback").textContent,/版本冲突.*2 条未清空.*共 3 条/);
        assert.ok(latest("暂存篮 · 已选 0 / 3"));
        assert.equal(latest("撤销").disabled,false);
        latest("撤销").click();
        await tick();
        assert.equal(writes.length,3);
        assert.deepEqual(basket.selections,[second,third,concurrent,...first]);
        """
    )


def test_clear_unknown_response_failed_refresh_and_recovery():
    javascript(
        DOM
        + """
        import {basketDrawer} from "./js/workspace.js";
        const items = [1,2,3].map(mid => ({ref:"av"+mid,source:{kind:"up",mid}}));
        globalThis.confirm = () => true;
        const writes = [];
        let reads = 0;
        basketDrawer({
          basket:async () => {
            reads++;
            if (reads === 1) return {revision:0,selections:items};
            if (reads === 2) throw new TypeError("offline");
            return {revision:2,selections:items.slice(2)};
          },
          basketEdit:async body => {
            writes.push(body);
            if (body.revision === 0) return {revision:1,selections:items.slice(1)};
            if (body.revision === 1) throw new TypeError("lost response");
            return {revision:3,selections:[items[2],items[0]]};
          },
        },assert.fail);
        await node("#open-basket").onclick();
        latest("清空").click();
        await tick();
        assert.equal(writes.length,2);
        assert.equal(reads,2);
        assert.match(node(".feedback").textContent,/待核对.*刷新失败/);
        assert.equal(latest("撤销").disabled,true);
        latest("刷新草稿").click();
        await tick();
        assert.equal(latest("撤销").disabled,false);
        latest("撤销").click();
        await tick();
        assert.deepEqual(writes[2],{revision:2,action:"add",items:[items[0]]});
        """
    )
