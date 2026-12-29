import json
import socket
import subprocess
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock

from kilidown.core.batch import Manifest, Selection
from kilidown.core.presets import snapshot
from kilidown.core.template import render, root_for, units
from kilidown.schemas import Request


def javascript(source, data):
    subprocess.run(
        ["node", "--input-type=module"],
        input=(
            'import assert from "node:assert/strict";\n'
            'import { pathPreview, presets } from "./js/model.js";\n'
            'import { workspace } from "./js/workspace.js";\n'
            f"const data = {json.dumps(data)};\n" + source
        ),
        cwd=Path(__file__).resolve().parents[1] / "web",
        encoding="utf8",
        timeout=20,
        check=True,
    )


def test_inspect_directory_uses_worker_render_and_part_identity(client, media, monkeypatch):
    first = replace(media, uploader="CON", title='<>:"/\\|?*你好' + "长标题😀" * 100)
    second = replace(first, p_index=3, cid=1338)
    remote = Mock()
    remote.resolve.side_effect = [first, second, replace(first, title="")]
    monkeypatch.setattr(client, "remote", lambda: remote)
    spec = snapshot(Request(inputs=[first.url]))
    for item in (first, second):
        path = client.inspect(item.url, include_formats=False)["path_preview"]
        assert path["preset"] == spec["preset"]
        directory = Path(path["sample_directory"])
        assert directory == render(
            root_for(), spec["naming_template"], item, spec["preset"], base=spec["base"]
        )
        assert directory.relative_to(root_for()).parts[0] == "_CON"
        assert "_________你好" in directory.name
        assert directory.name.endswith(f"_P{item.p_index:02}_{item.cid}_{spec['base']}")
        assert units(str(directory)) <= 205 and not directory.exists()
    assert "sample_directory" not in client.inspect(first.url, False)["path_preview"]
    assert len(remote.method_calls) == 3


def test_dry_run_only_returns_paths_from_local_snapshots(client, store, monkeypatch):
    template = "{quality}/{codec}/{title}"
    with monkeypatch.context() as patch:
        blocked = Mock(side_effect=AssertionError("unexpected upstream request"))
        patch.setattr(client, "remote", blocked)
        patch.setattr(socket.socket, "connect", blocked)
        single = client.request(Request(inputs=["av1"], naming_template=template), dry_run=True)
        parts = client.batch(
            Manifest(
                items=["av1"], defaults=Selection(expand="parts", parts=[2], naming_template=template)
            ),
            dry_run=True,
        )
        mixed = client.batch(
            Manifest(items=["av1", "av2", {"input": "av3", "naming_template": template}]),
            dry_run=True,
        )
        blocked.assert_not_called()
    assert not store.recent()
    path = single["path_preview"]
    assert path == parts["path_preview"]
    assert path["root"] == str(root_for()) and path["naming_template"] == template
    assert "sample_directory" not in path
    assert len(mixed["path_previews"]) == 2 and path in mixed["path_previews"]
    javascript(
        """
        assert.equal(pathPreview(data), "授权根目录 " + data.root + " · 模板 {quality}/{codec}/{title}");
        assert.equal(pathPreview(undefined), "");
        """,
        path,
    )


def test_workspace_invalidates_directory_and_late_dry_run(client, media, monkeypatch):
    monkeypatch.setattr(client.remote(), "resolve", lambda value: media)
    inspected = client.inspect(media.url, include_formats=False)
    javascript(
        """
        const sample = data.path_preview;
        const nodes = new Map();
        function node(selector) {
          if (["#encoding", "img", "#range"].includes(selector)) return null;
          if (!nodes.has(selector)) nodes.set(selector, {
            querySelector: node, querySelectorAll: () => [], classList: {toggle() {}},
            insertAdjacentHTML() {}, toggleAttribute() {}, value: "",
          });
          return nodes.get(selector);
        }
        globalThis.document = {querySelector: node, querySelectorAll: () => []};
        const download = node("#download");
        download.elements = new Proxy({}, {get: (_, name) => node(name)});
        const output = node("#output-path");
        const event = {preventDefault() {}};
        const requests = [];
        let finish;
        const app = {presets, defaultPreset: sample.preset, boot: {default_root: sample.root},
          api: {request(url) {
            requests.push(url);
            if (url === "/inspect") return {...data, inspected_part: {explicit:true}};
            return new Promise(resolve => { finish = resolve; });
          }}};
        const refresh = workspace(app);
        node("#source").value = data.canonical_url;
        node("preset").value = sample.preset;
        await node("#inspect").onsubmit(event);
        assert.ok(output.textContent.includes(sample.sample_directory));
        assert.match(output.textContent, /样例目录（P2）.*清晰度、编码、文件名、扩展名和体积待定.*最终路径可能变化/);
        const pending = download.onsubmit(event);
        node("preset").onchange({target:{value:"archive_4k"}});
        assert.ok(!output.textContent.includes(sample.sample_directory));
        finish({path_preview: {...sample, naming_template:"old-template"}});
        await pending;
        assert.ok(!output.textContent.includes("old-template"));
        refresh(sample.preset);
        assert.ok(!output.textContent.includes(sample.sample_directory));
        await node("#inspect").onsubmit(event);
        assert.ok(output.textContent.includes(sample.sample_directory));
        presets.find(p => p.preset_id === sample.preset).naming_template = "{cid}";
        refresh(sample.preset);
        assert.equal(output.textContent, "授权根目录 " + sample.root + " · 模板 {cid}");
        assert.deepEqual(requests, ["/inspect", "/jobs", "/inspect"]);
        """,
        inspected,
    )
