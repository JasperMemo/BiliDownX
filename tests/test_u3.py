"""Archive verification through the client and the browser page entry point."""

import time
from hashlib import sha256

from test_web_ui import javascript

from kilidown.core.template import root_for
from kilidown.domain import Failure


def register(store, archive, kind, fmt, lang=""):
    aid = f"{archive}-{kind}"
    path = root_for() / f"{aid}.{fmt}"
    path.parent.mkdir(exist_ok=True)
    path.write_bytes(b"abc")
    with store.tx() as db:
        db.execute(
            """INSERT INTO downloaded_assets VALUES(?,?,?,?,'default',?,3,?,?,
               'BV1xx411c7mD',1,'title','up',?,'{}',?)""",
            (
                aid,
                archive,
                kind,
                lang,
                str(path),
                sha256(b"abc").hexdigest(),
                fmt,
                "ai_transcript" if kind == "subtitle" else "archive_1080p",
                time.time(),
            ),
        )
    return path


def test_registered_scope_and_recheck(client, store):
    assert client.verify()["entries"] == []
    video = register(store, "A", "video", "mp4")
    register(store, "A", "subtitle", "srt", "zh")
    register(store, "B", "subtitle", "srt", "zh")
    entry = client.summary("A")
    assert not entry["has_manifest"] and entry["checked_at"] is None
    assert all(a["state"] == "unverified" and a["abs_path"] for a in entry["assets"])
    before = time.time()
    result = client.verify("A", incremental=True)
    assert before <= result["checked_at"] <= time.time()
    assert result["checked"] == result["hashed"] == 2
    (entry,) = result["entries"]
    assert entry["primary_verified"] and not entry["has_manifest"]
    for asset in entry["assets"]:
        assert asset["primary"] == (asset["kind"] == "video")
        assert asset["state"] == "verified" and asset["checked_at"] == result["checked_at"]
    assert client.verify("A", incremental=True)["reused"] == 2
    transcript = client.verify("B")["entries"][0]
    assert transcript["primary_verified"] and transcript["assets"][0]["primary"]
    video.write_bytes(b"xyz")
    changed = client.verify("A")
    assert changed["diagnostics"][0]["reason"] == "HASH_MISMATCH"
    assert next(a for a in changed["entries"][0]["assets"] if a["primary"])["state"] == "hash_changed"
    video.unlink()
    missing = client.verify("A")["entries"][0]
    assert next(a for a in missing["assets"] if a["primary"])["state"] == "missing_at_path"
    root = root_for()
    offline = root.rename(root.with_name("offline"))
    assert all(a["state"] == "inaccessible" for a in client.verify("A")["entries"][0]["assets"])
    offline.rename(root)
    video.write_bytes(b"abc")
    assert client.verify("A")["entries"][0]["primary_verified"]


def test_stream_failure_and_concurrent_publication(client, store, monkeypatch):
    register(store, "A", "video", "mp4")

    def invalid_stream(path, row):
        register(store, "B", "audio", "mp3")
        raise Failure("VERIFY")

    monkeypatch.setattr("kilidown.core.integrity.check_stream", invalid_stream)
    report = client.verify(deep=True)
    assert report["checked"] == report["probed"] == 1
    (entry,) = report["entries"]
    assert entry["archive_id"] == "A" and not entry["primary_verified"]
    assert entry["assets"][0]["state"] == "stream_invalid"
    assert entry["assets"][0]["diagnostic"] == "STREAM_INVALID"
    assert client.summary("B")["assets"][0]["state"] == "unverified"


def test_access_denied_is_not_missing(client, store, monkeypatch):
    register(store, "A", "audio", "mp3")

    def denied(*args):
        raise PermissionError

    monkeypatch.setattr("kilidown.core.integrity.inspect_file", denied)
    report = client.verify()
    assert report["diagnostics"][0]["reason"] == "IO_ERROR"
    assert report["entries"][0]["assets"][0]["state"] == "inaccessible"


def test_archive_page_races_and_diagnostics():
    javascript("""
        import {library} from "./js/archive.js";
        import {assetStatus} from "./js/ui.js";
        const quick = {dataset:{verify:"quick"}, toggleAttribute(){}};
        const next = {dataset:{page:"10"}};
        const list = {querySelectorAll: () => [next]};
        const message = {classList:{toggle(){}}}, report = {}, form = {}, input = {value:""};
        const nodes = {".list":list, ".feedback":message, ".report":report, form, input};
        const root = {querySelector:s => nodes[s], querySelectorAll:() => [quick]};
        globalThis.document = {querySelector:() => root};
        const calls = [];
        const api = {request:path => new Promise((resolve,reject) => calls.push({path,resolve,reject}))};
        const flush = () => new Promise(resolve => setImmediate(resolve));
        const asset = {asset_id:"s",kind:"subtitle",primary:true,created:1,state:"unverified"};
        const page = {entries:[{archive_id:"B",title:"字幕单件",assets:[asset]}],total:11};
        const leave = library({api});
        calls.shift().resolve({...page,next_cursor:10});
        await flush();
        assert.match(list.innerHTML,/已记录·待核验/);
        const old = quick.onclick();
        const late = calls.shift();
        next.onclick();
        calls.shift().resolve(page);
        await flush();
        const current = quick.onclick();
        const result = {checked:1,hashed:0,probed:0,reused:1,checked_at:123,
          entries:[{archive_id:"B",assets:[{...asset,state:"verified",checked_at:123}]}]};
        calls.shift().resolve(result);
        await flush();
        const reload = calls.shift();
        assert.match(reload.path,/offset=10/);
        reload.resolve(page);
        await current;
        late.resolve({checked:0});
        await old;
        assert.match(report.innerHTML,/检查复用 1/);
        assert.match(list.innerHTML,/主件.*字幕/s);
        assert.match(list.innerHTML,/核验于/);
        assert.match(list.innerHTML,/已登记资产核验通过/);
        assert.doesNotMatch(list.innerHTML,/全部完好|画质未知/);
        const recheck = quick.onclick();
        calls.shift().resolve({...result,reused:0,
          entries:[{archive_id:"B",assets:[{...asset,state:"inaccessible",diagnostic:"MISSING"}]}],
          diagnostics:[{archive_id:"B",asset_id:"s",reason:"MISSING"}]});
        await flush();
        calls.shift().resolve(page);
        await recheck;
        assert.match(report.innerHTML,/暂不可访问/);
        assert.doesNotMatch(report.innerHTML+list.innerHTML,/已删除|原位置缺失|核验通过/);
        assert.equal(assetStatus("missing_at_path","MISSING"),"原位置缺失");
        assert.match(assetStatus("hash_changed","HASH_MISMATCH"),/内容变化/);
        assert.equal(assetStatus("stream_invalid","STREAM_INVALID"),"流异常");
        form.onsubmit({preventDefault(){}});
        calls.shift().resolve({entries:[],total:0});
        await flush();
        assert.match(list.innerHTML,/媒体库为空/);
        const leaving = quick.onclick();
        leave();
        calls.shift().reject(Error("迟到错误"));
        await leaving;
        assert.doesNotMatch(message.textContent,/迟到错误/);
        assert.equal(calls.length,0);
    """)
