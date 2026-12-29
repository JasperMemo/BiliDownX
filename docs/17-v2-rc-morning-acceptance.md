# V2 RC 首次使用与晨间验收

2026-12-30 · Windows x64 · **内部源码候选**。签收点 `7f0fff7`，冻结源码 `ad544b7`。早班先看第 1 节操作，再用第 2 节核对证据。发布判断以第 3 节的真机记录为准。[完整门禁与已知边界](16-v2-rc-release-readiness-report.md)

## 1. 五分钟离线体验

在本机新开一个 PowerShell 窗口。沿用已同步的 Python 3.14.6 环境，需有 uv 和 Node。复制整块，打开终端打印的完整地址，保留 `?demo=1`。以下命令将应用数据、缓存、解释器与临时路径定向到 D 盘。浏览器与系统级写入需另用 ProcMon 核对。

```powershell
Set-Location -LiteralPath 'D:\Orca workspace\Kilidown\v2-rc'
$root = Join-Path $PWD '.kilidown-tmp'
if (!(Test-Path "$root\.venv\Scripts\python.exe")) { throw '缺少已同步的 RC 环境' }
$env:TEMP=$env:TMP=$env:TMPDIR=$root
$env:APPDATA=$env:LOCALAPPDATA=$env:USERPROFILE=$env:HOME=$root
$env:XDG_CACHE_HOME=$env:XDG_CONFIG_HOME=$root
$env:UV_CACHE_DIR="$root\uv-cache"
$env:UV_PYTHON_INSTALL_DIR="$root\python"
$env:UV_PYTHON_BIN_DIR="$root\bin"
$env:UV_PROJECT_ENVIRONMENT="$root\.venv"
$env:KILIDOWN_HOME="$root\morning-demo"
$env:PYTHONDONTWRITEBYTECODE='1'
$env:PYTEST_ADDOPTS='-o cache_dir=.kilidown-tmp/pytest-cache'
$demo = @'
import runpy, socket, threading, http.client
from http.server import ThreadingHTTPServer
host = '127.0.0.1'
handler = runpy.run_path('web/demo.py')['Demo']
with ThreadingHTTPServer((host, 0), handler) as srv:
    port = srv.server_port
    thread = threading.Thread(target=srv.serve_forever)
    thread.start()
    try:
        conn = http.client.HTTPConnection(host, port, timeout=5)
        conn.request('GET', '/?demo=1')
        response = conn.getresponse()
        assert response.status == 200 and response.read()
        conn.close()
        print(f'http://{host}:{port}/?demo=1', flush=True)
        input('Press Enter to stop: ')
    finally:
        srv.shutdown()
        thread.join()
with socket.socket() as probe:
    assert probe.connect_ex((host, port)) == 10061
print('Released', port)
'@
uv run --offline --locked python -c $demo
$LASTEXITCODE
```

1. 确认页头显示“演示模式”。记下任务列表原有数量，返回“视频解析”。点“填入示例”再点“浏览”，查看分 P。输入 `BV1xx411c7mD?p=2` 后点“解析”。若出现分 P 范围框，填 `2` 并确认已选 1 项。
2. 在“下载设置”选 1080P 高清归档和 yutto。展开轨道选项，选可用音视频轨道并点“核验轨道组合”。应看到核验反馈，任务数保持原值。手选轨道仅供检查，实际下载依预设执行，精确帧率和 HDR 无保证。
3. 点“加入暂存篮”，核对只有 1 项。点“预览全篮”，查看全篮生效预设与目标数。预览覆盖全篮，勾选用于移除。预设有变化时重新预览。
4. 在演示模式双击“提交全篮”，任务列表应只增加 1 项。演示数据在页面内模拟，刷新会重置。多来源清空逐来源执行，撤销仅限当前页。
5. **清理**：关闭页面，在原终端按 Enter。脚本关闭服务并验证连接被拒绝，预期显示 `Released` 与端口号、退出码 0。需要复跑时继续用本窗口执行附录，结束后关闭专用窗口以撤销环境变量。复跑脚本自动清理本轮独立数据库目录。保留共用的 uv 缓存与虚拟环境。

## 2. 本次实测与失败定位

**真实回环实测**。附录脚本在 `127.0.0.1:3807` 启动生产 `create_app`，生产 JS Client 从 bootstrap 取得本次会话令牌，每次 POST 带同源 Origin 与 CSRF 请求头。13 次 HTTP 请求均返回 200。下列步骤共用一个进程，逐步断言全部通过，整条命令退出 0。HTTP 状态与进程退出码分列记录。

| 步骤 | 实测 | 失败先查 |
| --- | --- | --- |
| GET bootstrap、presets | 200 × 2，客户端未进入 demo | 403 检查同源与当前会话，重新连接 |
| POST explore、inspect、tracks/plan，再 GET jobs | 200 × 4，P2、CID 1337，严格核验、AAC，任务 0 | 先解析同一分 P 再核验，检查 J1 轨道测试 |
| GET basket、POST basket/edit、basket/preview，再 GET jobs | 200 × 4，1 个下载目标、0 个未决项，任务 0 | 409 刷新草稿并重新预览，429 等待冷却 |
| POST basket/submit 两次，再 GET jobs | 200 × 3，双击只发 1 次，另用相同请求重放 1 次，回执相同 | 检查预览版本、摘要和幂等键，响应中断时先查任务 |
| SQLite 与服务退出 | 1 条 queued、模拟 worker 调用 1 次。关停后连接被拒绝（10061），原端口重新绑定成功 | 查 `jobs.spec` 和 `src/kilidown/core/basket_submit.py`。端口异常运行 `Get-NetTCPConnection -LocalPort 3807 -State Listen`，换成本轮端口核对进程 |

**预设对账**。生产 `basketDrawer` 的提交按钮关联摘要显示 `archive_1080p · yutto · 1080P · MP4`，附件为 JPG、SRT、元数据、NFO。提交体仅传版本、计划摘要和幂等键。服务端以冻结预览入队，唯一一条 `jobs.spec.batch[0].options` 的 preset 与 base 均为 `archive_1080p`，引擎 yutto、格式无覆盖、附件一致。内置预设映射为质量 80、MP4。直接下载按钮的摘要与请求另由附录 J2 测试核对。

**模拟替身**。附录复用 `tests/conftest.py` 的隔离目录、真实 SQLite 与客户端，J1 的 `remote` 提供离线元数据，J2 的 DOM 替身执行生产按钮处理函数，`ensure_worker` 仅记录调用并返回 starting。实测止于入队，无站点登录、媒体下载或成品。第 1 节只实跑了演示首页 GET 200、退出和端口释放（8474，退出 0），界面目测待人工完成。`scripts/perf/benchmark.py` 的 `SyntheticMedia` 与 `measure` 已有探索、解析和核验样例，缺少篮子预览所需的 resolve，本轮使用 J1 样例。

| 本机命令 | 结果 | 退出码 |
| --- | --- | --- |
| 第 1 节演示启动与清理 | 以空行模拟 Enter，服务关闭 | 0 |
| 附录六项 J1/J2 测试 | 6 passed | 0 |
| 附录正向链（含 Node 子进程） | 13 次请求，任务数 0 → 0 → 1，关停及重绑通过 | Node 0，Python/uv 0 |
| `uv run --offline --locked python -m kilidown web serve --help` | CLI 入口可读 | 0 |
| `git diff --exit-code ad544b7 HEAD -- src web tests scripts desktop` | 冻结路径无差异 | 0 |

## 3. 待人工与真机验收，按顺序执行

1. **Windows x64**。先核对工具锁、实际 ffmpeg/ffprobe 架构与哈希、冻结工具和 hooks，再做 Rust 构建、签名与签名验证。干净机安装后打开真窗，执行一次启动、退出、重启。记录宿主与子进程 PID、监听端口，退出后确认进程消失、端口释放。ProcMon 从安装前抓到退出后，按进程树和系统盘路径核查写入。当前待补产物和实机记录。
2. **版本与素材**。标准版离线检查内置双件，轻量版先验缺件提示，再指定可信目录核对识别。复用同一份已有素材，分别记录 MP4、MOV、MKV 输出路径和轨道信息，导入真实剪辑软件检查画面、同步、色彩与动态 HDR。MOV 走本地后处理，下载页尚无该选项。参阅[工具锁与版本约定](12-ffmpeg-bundle-and-license-audit.md)和[格式回归](13-legacy-format-matrix-and-regression.md)。
3. **macOS arm64 / x64**。两个原生 runner 分别收集并运行全量测试、doctor 与冒烟，核验架构、签名、公证及干净机安装、真窗启动、退出。缺工具、签名或设备时逐目标记录“阻塞”和缺件。`native-ready` 保持 `exit 1`，缺签阻断保留。

## 附录：离线复跑

在第 1 节按 Enter 后的同一 PowerShell 窗口执行。任一步非零时保留失败步骤与状态码，排查时避免复制请求头或完整会话响应。

```powershell
uv run --offline --locked pytest -q `
  tests/test_j1_wiring.py::test_explore `
  tests/test_j1_wiring.py::test_tracks_from_inspection_only `
  tests/test_j1_wiring.py::test_basket `
  tests/test_j2_wiring.py::test_drawer_conflict_clear_undo_and_single_submit `
  tests/test_j2_wiring.py::test_inspect_stage_and_immediate_download_are_independent `
  tests/test_j2_wiring.py::test_basket_summary_uses_effective_policies_and_invalidates_late_preview
$LASTEXITCODE
```

<details>
<summary>展开复制真实回环正向链（临时端口，每轮独立数据库）</summary>

```powershell
@'
import sys, socket, time, tempfile, threading, json, uvicorn, pytest
from pathlib import Path

sys.path.insert(0, str(Path("tests").resolve()))
import conftest as fixtures
from test_j1_wiring import remote
from test_j2_wiring import DOM, javascript, create_app
from unittest.mock import Mock

with (
    tempfile.TemporaryDirectory(dir=Path(".kilidown-tmp").resolve()) as folder,
    pytest.MonkeyPatch.context() as mp,
):
    root = Path(folder)
    fixtures.isolated.__wrapped__(root, mp)
    store = fixtures.store.__wrapped__()
    client = fixtures.client.__wrapped__(store, fixtures.vault.__wrapped__(), mp)
    media = fixtures.media.__wrapped__()
    remote.__wrapped__(client, media, mp)
    worker = Mock(return_value="starting")
    mp.setattr("kilidown.core.client.ensure_worker", worker)
    host = "127.0.0.1"
    server = uvicorn.Server(
        uvicorn.Config(
            create_app(client, Path.cwd()), host=host, port=0, log_level="error", proxy_headers=False
        )
    )
    with socket.socket() as sock:
        sock.bind((host, 0))
        port = sock.getsockname()[1]
        print("port", port, flush=True)
        thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        thread.start()
        try:
            for i in range(200):
                if server.started:
                    break
                time.sleep(0.05)
            assert server.started
            javascript(
                DOM
                + 'const origin="http://127.0.0.1:'
                + str(port)
                + '";\n'
                + r"""
import {Client} from "./js/api.js";
import {basketDrawer} from "./js/workspace.js";
let sent, count=0;
const api=new Client(async (path,init)=>{
  init.headers.Origin=origin;
  if(init.method==="POST") assert.ok(init.headers["X-Kilidown-Token"]);
  if(path==="/api/basket/submit"){
    if(!sent) sent=JSON.parse(init.body);
    else assert.ok(JSON.stringify(sent)===init.body);
    count++;
  }
  const r=await fetch(origin+path,init);
  console.log(init.method,path,r.status);
  assert.equal(r.status,200);
  if(path==="/api/basket/preview"){
    const plan=(await r.clone().json()).data;
    assert.equal(plan.counts.download,1);
    assert.equal(plan.unresolved.length,0);
  }
  return r;
});
await api.connect();
assert.equal(api.demo,false);
const catalog=await api.request("/presets");
const input="BV1xx411c7mD?p=2";
const info=await api.explore({input});
assert.equal(info.current.cid,1337);
await api.request("/inspect",{input});
const tracks=await api.tracksPlan({bvid:"BV1xx411c7mD",cid:info.current.cid,constraints:{codec:"AVC",audio_id:30280}});
assert.ok(tracks.snapshot.strict && tracks.audio.codec==="AAC");
assert.equal((await api.request("/jobs")).total,0);
const receipts=[];
const stage=basketDrawer(api,receipt=>receipts.push(receipt),{presets:catalog.presets,defaultPreset:catalog.default_preset_id});
await stage([{ref:"BV1xx411c7mD",p:2,source:{kind:"up",mid:info.up.mid},overrides:{preset:"archive_1080p"}}]);
await node("#basket-preview").onclick();
const summary=node("#basket-summary").textContent;
console.log(summary);
assert.match(summary,/archive_1080p.*yutto.*1080P.*MP4.*JPG.*SRT.*NFO/);

assert.equal((await api.request("/jobs")).total,0);
const submit=node("#basket-submit");
assert.equal(submit.disabled,false);
await Promise.all([submit.onclick(),submit.onclick()]);
assert.equal(count,1);
assert.equal(receipts.length,1);
assert.deepEqual(Object.keys(sent).sort(),["idempotency_key","plan_digest","revision"]);
const replay=await api.basketSubmit(sent);
assert.ok(JSON.stringify(replay)===JSON.stringify(receipts[0]));
assert.equal((await api.request("/jobs")).total,1);
console.log("double click=1 POST, replay receipt identical, jobs 0/0/1");
"""
            )
            jobs = store.rows("SELECT status,spec FROM jobs")
            assert len(jobs) == 1
            spec = json.loads(jobs[0]["spec"])
            from kilidown.schemas import PRESETS

            [leaf] = spec["batch"]
            opt = leaf["options"]
            assert jobs[0]["status"] == "queued" and worker.call_count == 1
            assert opt["preset"] == opt["base"] == "archive_1080p" and opt["engine"] == "yutto"
            base = PRESETS[opt["base"]]
            assert base["quality"] == 80 and base["container"] == "mp4" and not opt["format"]
            assets = opt["assets"]
            assert assets["cover"] == "jpg" and assets["subtitles"] == "srt"
            assert assets["metadata_json"] and assets["nfo"]
            print("SQLite: 1 queued, 1 worker call, archive_1080p/yutto/80/mp4, assets OK")
        finally:
            server.should_exit = True
            thread.join(10)
            assert not thread.is_alive()
    with socket.socket() as probe:
        assert probe.connect_ex((host, port)) == 10061
    with socket.socket() as fresh:
        fresh.bind((host, port))
        print("10061 and rebound", port)
'@ | uv run --offline --locked python -
$LASTEXITCODE
```

</details>
