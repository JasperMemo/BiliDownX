# Kilidown Windows 开发态性能基线与优化建议

2026-12-30 在业务基线 `d36bc0c`、测量脚本 `69cc24d` 上运行 3 轮。优先处理 `doctor` 中重复的媒体工具预检和 CLI 帮助入口的导入成本。一次诊断实测启动了 18 个 FFmpeg 系列进程，单次帮助命令的 CLI 模块累计导入耗时约 432 ms。

## 环境与复现

Windows 11 10.0.26200 SP0，AMD64，20 个逻辑处理器，D 盘工作树，CPython 3.14.6，锁定开发依赖，禁用字节码写入。开发态只读调用 `C:\ffmpeg\bin` 中的 9.1-full_build 工具。基准运行前在非 C 盘工作树根目录用 PowerShell 准备环境，依赖同步可使用已填充的缓存。

```powershell
$kdRoot = (Get-Location).Path
if ($kdRoot -notmatch '^[A-BD-Z]:\\') { throw '需要授权的非 C 盘工作树' }
$kdTmp = Join-Path $kdRoot '.kilidown-tmp'
New-Item -ItemType Directory -Force -Path $kdTmp | Out-Null
foreach ($kdName in 'TEMP','TMP','TMPDIR','APPDATA','LOCALAPPDATA','XDG_CACHE_HOME') {
    [Environment]::SetEnvironmentVariable($kdName, $kdTmp, 'Process')
}
$env:UV_CACHE_DIR = Join-Path $kdTmp 'uv-cache'
$env:UV_PYTHON_INSTALL_DIR = Join-Path $kdTmp 'python'
$env:UV_PYTHON_DOWNLOADS = 'never'
$env:KILIDOWN_HOME = Join-Path $kdTmp 'state'
$env:PYTHONDONTWRITEBYTECODE = '1'
$env:RUFF_CACHE_DIR = Join-Path $kdTmp 'ruff'
uv lock --check
uv sync --locked --python 3.14.6
uv run --locked pytest -q tests/test_perf_smoke.py
uv run --locked python scripts/perf/benchmark.py --rounds 3 --json
```

脚本在 `.kilidown-tmp/perf-*` 下新建配置、归档根和临时状态，退出清理。采用访客空库、单分 P 合成视频及一条 AVC 视频轨与一条 AAC 音频轨。只向 127.0.0.1 随机端口发请求。冒烟测试通过 Python 审计钩子检查文件写入、SQLite 打开和套接字连接，覆盖基准进程及正常加载 sitecustomize 的 Python 子进程。原生工具、隔离模式子进程的内部系统调用超出钩子覆盖范围。

每组保留原始样本。P95 取升序第 `ceil(0.95 × n)` 项，3 轮时等于最大值，适合排查量级。复核尾延迟应在同机相同电源和后台负载下交替运行基线与候选版本，增加轮数。本表仅代表本机源码运行，未测冻结客户端、WebView 绘制、联网登录或下载、大库、并发负载及其他平台。

## 启动与 API 耗时

| JSON 指标 | 中位数 ms | P95 ms |
| --- | ---: | ---: |
| `help_cold` | 487.486 | 490.182 |
| `help_warm` | 485.142 | 487.342 |
| `doctor_cold` | 3926.471 | 3943.045 |
| `doctor_warm` | 4045.826 | 4264.251 |
| `handshake` | 895.746 | 955.566 |
| `through_health` | 1276.682 | 1355.699 |
| `health` | 297.077 | 324.836 |
| `bootstrap` | 4.300 | 27.271 |
| `auth/status` | 25.623 | 25.824 |
| `basket` | 34.688 | 35.128 |
| `jobs` | 8.423 | 18.740 |
| `library` | 8.242 | 28.380 |
| `explore` | 126.913 | 137.272 |
| `inspect` | 84.063 | 90.345 |
| `tracks/plan` | 20.117 | 31.711 |

- CLI 每次启动独立的 `python -s -m kilidown` 进程，计时至退出并取回输出。每轮分别对 `--help` 和 `doctor --json` 用新建状态目录首跑（cold），紧接着复用该目录再跑（warm）。系统文件缓存自然保留，帮助命令几乎无状态，暖跑也可能更慢。计时排除 uv 环境准备。
- 原始 Sidecar 从创建进程前计至私有管道 ready 帧验证完成（handshake），以及首个受保护健康请求通过（through_health）。表内 health 为紧随其后的第二次调用。其余 GET 按表中次序各请求一次，每次新建 HTTP 连接，含鉴权、传输、JSON 解码及成功包检查。
- 每轮另起独立 Sidecar，仅以合成对象替换 `Client.remote`。获取 bootstrap 后带会话、Origin 和 CSRF 依次 POST explore、inspect、tracks/plan。后者使用 inspect 生成的真实进程内选轨快照。数值含首次按需导入和本地处理，远端短链跳转、签名接口、实际网络等待均未测量。

## Windows 工作集

| 进程指标 | 中位数 MiB | P95 MiB |
| --- | ---: | ---: |
| `help_cold_peak` | 40.988 | 41.355 |
| `help_warm_peak` | 41.039 | 41.168 |
| `doctor_cold_peak` | 90.496 | 90.750 |
| `doctor_warm_peak` | 90.047 | 90.227 |
| `sidecar_idle` | 64.691 | 64.926 |
| `sidecar_peak` | 68.391 | 68.535 |

通过锁定依赖 pywin32 的 `GetProcessMemoryInfo` 读取实际解释器句柄。CLI 退出后取峰值，原始 Sidecar 完成 GET 序列并静置 500 ms 后读取当前与截至该时的峰值。每项只计对应 PID，工具子进程和合成 Sidecar 单独运行。短时静置样本仅用于启动后对比。

## 静态资产与候选依赖

`web/` 和 `assets/brand/` 的静态文件共 303,334 B，其中 `web/features/` 16,559 B、品牌资源 203,057 B。按扩展名和桌面排除规则过滤测试、mock 和非静态文件，子目录只计一次。使用 `desktop/stage_ui.py` 实际暂存后，清单内资源共 205,285 B，差额恰为预览图的 98,049 B，清单文件本身另计。

| 静态资产 Top 10 | 字节 |
| --- | ---: |
| `assets/brand/preview.png` | 98,049 |
| `assets/brand/icon.png` | 57,417 |
| `assets/brand/favicon.ico` | 43,566 |
| `web/js/workspace.js` | 19,871 |
| `web/js/archive.js` | 10,589 |
| `web/js/jobs.js` | 10,006 |
| `web/styles/console.css` | 9,785 |
| `web/js/model.js` | 7,179 |
| `web/js/ui.js` | 6,577 |
| `web/js/app.js` | 6,144 |

`.venv/Lib/site-packages` 顶层目录递归逻辑大小合计 87,205,788 B，排除 `.dist-info` 和顶层散文件，包含开发工具及安装包自带的测试文件。pywin32 等分布会拆成多个目录。另以 `Get-Item C:\ffmpeg\bin\ffmpeg.exe,C:\ffmpeg\bin\ffprobe.exe | Select-Object Name,Length` 读取本机开发工具大小，分别为 231,078,400 和 230,862,848 B。实际 onedir 体积取决于冻结收集规则、解释器、DLL 和最终获准分发的工具版本。

| 依赖目录 Top 15 | 字节 |
| --- | ---: |
| `PIL` | 14,747,785 |
| `cryptography` | 10,768,700 |
| `yt_dlp` | 10,068,929 |
| `pydantic_core` | 6,054,901 |
| `yutto` | 5,684,327 |
| `pygments` | 4,592,799 |
| `curl_cffi.libs` | 4,051,456 |
| `pythonwin` | 3,642,723 |
| `win32` | 3,610,585 |
| `win32comext` | 2,783,805 |
| `pydantic` | 1,836,273 |
| `biliass` | 1,799,101 |
| `mcp` | 1,611,333 |
| `_pytest` | 1,426,063 |
| `rich` | 1,218,165 |

## 优化顺序与回归验证

以下收益按可移除的工作量或可缓解的等待描述，尚待改动后复测。

| 优先项与风险 | 瓶颈证据 | 目标文件、改动及预期收益 | 验证 |
| --- | --- | --- | --- |
| 1. 诊断工具解析，低 | doctor 冷跑 3,926 ms。单独给 `doctor()` 挂 `sys.addaudithook` 统计 `subprocess.Popen`，观察到 ffmpeg、ffprobe 各 9 次。每次解析成对预检会执行两次版本和两次格式查询。 | `src/kilidown/core/client.py` 的 `doctor()` 第 60、86 行在同一轮循环两次调用 `binary(name)`。先存局部变量供调用和报告共用，正常路径可少 8 次工具启动，且报告指向实际执行路径。再评估用 `src/kilidown/adapters/downloaders/tools.py` 的 `resolve_tools()` 为本次诊断一次性解析双件，保留完整校验和错误码。 | 重测冷暖分布并计数，第一步预期各 5 次。对照成功 JSON、缺件、配置变化、哈希和架构错误。 |
| 2. CLI 帮助启动，低 | 冷暖均约 0.49 s。另跑一次 `python -X importtime -m kilidown --help`，CLI 累计 432 ms，内含 schemas 223 ms、pydantic 113 ms，嵌套累计值不可相加。 | `src/kilidown/entrypoints/cli/__init__.py` 将 Client、鉴权和执行模型的导入移到命令分派阶段。将 `src/kilidown/schemas/__init__.py` 的 PRESETS 选项来源移至轻量模块并保留原导出，减少只看帮助时的模型构建。 | 比较 importtime、帮助耗时与峰值，逐级对照帮助文本、非法参数、退出码及 JSON 错误。 |
| 3. 启动健康检查，中 | 握手约 896 ms，首个健康检查完成约 1,277 ms，复查约 297 ms。`health()` 每次经 binary 触发完整双件预检。 | `src/kilidown/entrypoints/web/__init__.py` 与 `src/kilidown/adapters/downloaders/tools.py` 先合并并发的同一检查，再评估仅对健康显示短时复用成功结果，配置、锁文件或工具变更立即失效。重复查询可少启动四个进程。首次检查仍需完整验证。 | 测首查、复查和并发调用，替换或移除工具后检查可用状态，下载执行和 doctor 独立复核。 |
| 4. 地址解析与选轨，中 | 合成 explore 127 ms、inspect 84 ms。两条路径均调用 video_info，真实短链还可能逐跳请求。 | `src/kilidown/core/client.py`、`src/kilidown/adapters/bilibili/__init__.py` 对同一账号代次、规范地址及分 P 的并发 video_info 请求合并在途工作，保留逐跳地址验证、冷却与选轨时效。减少同时解析同一输入的重复远端请求。 | 合成延迟与请求计数覆盖相同输入、不同分 P、切换账号、异常重试和冷却，检查快照隔离。 |
| 5. 登录并发，中高 | 访客状态 25.6 ms。代码显示 Login.start 与 poll 在同一把锁中做远端请求，logout 也依赖此锁。扫码耗时待测。 | `src/kilidown/entrypoints/web/__init__.py` 和 `src/kilidown/adapters/auth/__init__.py` 拆出锁外请求与锁内提交，保存前核对会话 ID 和凭据代次，合并同一会话的并发轮询。缩短刷新与退出排队。 | 模拟慢轮询、重复刷新及退出竞态，断言旧响应无法写回、同会话只有一次在途查询。 |
| 6. 任务页与后台负载，中 | 空库 jobs 8.4 ms。`web/js/jobs.js` 的 load 遍历所有分页再为可见任务逐条取摘要，活跃任务触发 3.5 秒刷新。 | `web/js/jobs.js`、`src/kilidown/entrypoints/web/__init__.py` 和 `src/kilidown/core/client.py` 实现服务端状态筛选和可见页摘要，隐藏时暂停定时刷新，恢复时补一次同步。减少大库请求、DOM 重绘及后台唤醒。 | 合成多页混合状态任务，对比请求数、切页首绘、隐藏时 CPU 与工作集，核对筛选、SSE 断线及终态。 |
| 7. onedir 体积，中 | 两个开发版媒体工具共 461,941,248 B，明显超过 Python 依赖目录总量。PIL、cryptography、yt_dlp 为前三大目录。 | 按 `docs/08-packaging-and-distribution-adr.md` 和 `docs/12-ffmpeg-bundle-and-license-audit.md` 在 `pyproject.toml` 锁定的运行依赖上做冻结清单审计。优先对比合规的精简双件构建，核对 pythonwin、_pytest 等是否被误收集，复用 `desktop/stage_ui.py`。收益以实际收集文件差额计。 | 对照 onedir 文件明细、签名及许可证，运行 doctor、封面、字幕、两引擎、媒体探测与混流用例，复测冷启动。 |

## 优化前后实测对比

2026-12-30 在同一 Windows 工作树、同一虚拟环境中，先对 `0adea3b` 复测，再对本次改动运行相同的 `uv run --locked python scripts/perf/benchmark.py --rounds 3 --json`。下表以本次复测为对照，前文保留首次基线。单位为 ms，三轮的 P95 即最大样本。

| 指标 | 优化前三轮 | 优化后三轮 | 中位数变化 | P95 变化 |
| --- | --- | --- | --- | --- |
| `doctor_cold` | 4298.610、3968.447、3924.706 | 2878.949、2888.309、3050.016 | 3968.447 → 2888.309（降低 27.2%） | 4298.610 → 3050.016 |
| `doctor_warm` | 3915.729、4102.656、3867.843 | 2911.858、2935.163、2969.688 | 3915.729 → 2935.163（降低 25.0%） | 4102.656 → 2969.688 |

两次另用 `sys.addaudithook` 统计单轮 `doctor()` 的 `subprocess.Popen` 事件。ffmpeg、ffprobe 各从 9 次降至 2 次，合计少启动 14 个进程。两次返回的四个工具路径和版本首行均一致。每轮只解析一对工具，先完成锁文件、路径、大小、适用的 SHA-256 和架构检查，再各执行一次 `-version` 与 `-formats`，通过版本、构建配置和能力检查后复用版本首行。下一轮重新校验，回归测试覆盖同大小篡改、版本错误和能力缺失。

本次只调整第 1 项。其余建议涉及其他入口、并发状态或发行构建。Sidecar 的 `health` 中位数从 288.273 ms 变为 303.599 ms，仍逐次完整预检。三轮顺序测量仅反映本机开发态样本，未测发行包大文件哈希耗时。
