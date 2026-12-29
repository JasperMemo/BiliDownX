import json
import socket
import subprocess
from pathlib import Path
from unittest.mock import Mock

from kilidown.adapters import downloaders
from kilidown.adapters.bilibili import Bili
from kilidown.core.batch import Manifest
from kilidown.schemas import Request


def javascript(source, data=None):
    subprocess.run(
        ["node", "--input-type=module"],
        input=(
            'import assert from "node:assert/strict";\n'
            'import {parseParts, codecCandidates, codecHint, offlinePreview} from "./js/model.js";\n'
            'import {specification, encodingPanel} from "./js/workspace.js";\n'
            f"const data = {json.dumps(data)};\n" + source
        ),
        encoding="utf8",
        cwd=Path(__file__).resolve().parents[1] / "web",
        check=True,
        timeout=20,
    )


def test_inspect_only_requested_part_with_one_subtitle(client, store, monkeypatch):
    info = {
        "bvid": "BV1xx411c7mD",
        "owner": {"name": "demo"},
        "title": "video",
        "pubdate": 1700000000,
        "pages": [{"cid": n, "part": f"Part {n}", "duration": n} for n in range(1, 4)],
    }
    with store.tx() as db:
        db.execute(
            """INSERT INTO downloaded_assets VALUES(
            'a','archive','subtitle','zh','default','sample.srt',1,'hash','srt',
            ?,3,'video','demo','ai_transcript','{}',1)""",
            (info["bvid"],),
        )
    remote = client.remote()
    monkeypatch.setattr(remote, "json", lambda *args: info)
    formats = Mock(
        return_value={
            "advertised_qualities": [120, 80],
            "available_qualities": [80],
            "tracks": [
                {"type": "video", "id": 80, "codecs": "avc1", "identity": "internal"},
                {"type": "audio", "codecs": "mp4a", "bandwidth": 128000},
            ],
        }
    )
    monkeypatch.setattr(remote, "formats", formats)
    monkeypatch.setattr(remote, "languages", lambda media: [{"lan": "zh"}])
    result = client.inspect("https://www.bilibili.com/video/BV1xx411c7mD?p=3", include_pages=True)
    assert result["inspected_part"] == {"page": 3, "cid": 3, "title": "Part 3", "explicit": True}
    assert result["already_archived"] and result["available_codecs"] == ["avc1", "mp4a"]
    assert "identity" not in result["tracks"][0]
    assert formats.call_count == 1 and formats.call_args.args[0].cid == 3
    assert not client.inspect("av1", include_pages=True)["already_archived"]
    javascript(
        r"""
        const html = specification(data);
        assert.match(html, /仅查看 P3 · Part 3\s+· CID 3/);
        assert.match(html, /有记录·待核验/);
        assert.match(html, /平台宣称.*4K 档位/);
        assert.match(html, /实返可选.*1080P/);
        assert.doesNotMatch(html, /实返可选.*4K|已归档|60 fps/);
        assert.match(html, /帧率 未知/);
        assert.match(html, /需登录.*权益.*下载将失败/);
        assert.match(html, /字幕 zh/);
        const locked = specification({available_qualities:[116], subtitle_error:{code:"ERR_AUTH_REQUIRED"}});
        assert.match(locked, /查看字幕需登录/);
        assert.doesNotMatch(locked, /60/);
        assert.match(encodingPanel(data), /音频 mp4a · 128 kb/);
        assert.doesNotMatch(encodingPanel(data), /HEVC|AV1|大小 0|粗估/);
        for (const empty of ["", "  "]) assert.throws(() => parseParts(empty, 7), /1,3-5.*P7/);
        """,
        result,
    )


def test_purpose_guidance_and_optional_details():
    javascript(
        """
        const base = {type:"video", id:80, average_total_bitrate:8000};
        const sample = {duration_sec:10, tracks:[
          {...base, codecs:"avc1", size_bytes:12345, width:1920, height:1080},
          {...base, codecs:"hev1", dynamic_range:"HDR", frame_rate:24},
          {type:"video", id:80, codecs:"av01", bandwidth:64000},
          {type:"video", id:80, codecs:"other"},
        ]};
        const candidates = codecCandidates(sample);
        const names = candidates.map(c => c.codec);
        assert.deepEqual(names, ["AVC","HEVC","AV1"]);
        assert.deepEqual(candidates[0].details, ["1920×1080","大小 12345 B"]);
        assert.deepEqual(candidates[1].details, ["24 fps","HDR","粗估 10000 B"]);
        assert.deepEqual(candidates[2].details, ["64 kb/s"]);
        for (const purpose of ["play","source","space"]) {
          assert.match(codecHint(names, purpose, false), /AVC/);
          assert.match(codecHint(names, purpose, true, "AV1"), /手动偏好 AV1/);
        }
        assert.match(codecHint(names, "space", true), /HEVC/);
        assert.doesNotMatch(codecHint(["AVC"], "space", true), /HEVC/);
        assert.match(codecHint(names, "space", true, "AVC"), /手动偏好 AVC/);
        const html = encodingPanel(sample);
        assert.match(html, /通用播放.*保留素材.*节省空间/);
        assert.match(html, /剪辑兼容性待验证/);
        assert.match(html, /已确认目标软件支持时选用 AV1/);
        assert.ok(html.includes("同一清晰度下，不同编码的文件大小可能差很多。文件更大，画面未必更清晰。"));
        """
    )


def test_offline_preview_zero_jobs_and_no_extra_io(client, store, monkeypatch):
    inputs = [f"av{i}" for i in range(1, 11)]
    with monkeypatch.context() as patch:
        guards = []
        for obj, name in (
            (Bili, "request"),
            (socket.socket, "connect"),
            (downloaders.Engine, "execute"),
            (downloaders, "probe"),
            (subprocess, "Popen"),
        ):
            guard = Mock(side_effect=AssertionError(name))
            patch.setattr(obj, name, guard)
            guards.append(guard)
        single = client.request(Request(inputs=inputs[:1]), dry_run=True)
        batch = client.batch(Manifest(items=inputs), dry_run=True)
        for guard in guards:
            guard.assert_not_called()
    assert store.one("SELECT count(*) AS n FROM jobs")["n"] == 0
    for receipt, count in ((single, 1), (batch, 10)):
        assert receipt["accepted_inputs"] == count
        assert receipt["resolution_complete"] is False and "job_id" not in receipt
    javascript(
        """
        import child from "node:child_process";
        import {syncBuiltinESMExports} from "node:module";
        let requests = 0, processes = 0;
        globalThis.fetch = () => { requests++; throw Error("unexpected request"); };
        for (const method of ["exec", "execSync", "spawn", "spawnSync", "execFile", "execFileSync", "fork"]) {
          child[method] = () => { processes++; throw Error("unexpected process"); };
        }
        syncBuiltinESMExports();
        assert.match(offlinePreview(data.single), /输入数 1 · 未展开 · 目标数待定 · 未创建任务/);
        assert.match(offlinePreview(data.batch), /输入数 10 · 未展开 · 目标数待定 · 未创建任务/);
        for (let i = 0; i < data.batch.accepted_inputs; i++) {
          const item = {tracks:[{type:"video", id:80, codecs:"hvc1"}]};
          assert.match(encodingPanel(item), /HEVC/);
          assert.match(codecHint(codecCandidates(item).map(c => c.codec), "space", true), /HEVC/);
        }
        assert.equal(requests, 0);
        assert.equal(processes, 0);
        """,
        {"single": single, "batch": batch},
    )
