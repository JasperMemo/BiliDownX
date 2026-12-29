# Kilidown v1.0 产品与工程蓝图

2026-12-29 · 提议稿 · 基线 `integration/w1-trial-merge@e1a67db` · 仅 Windows x64、macOS arm64 与 x64。Linux 不支持、不打包，也不设 Linux CI 作业。

**v1.0 的交付标准**是普通用户双击打开独立窗口，选好数据和归档位置，按需扫码，粘贴链接、选 P、确认规格与范围、提交，再从任务列表找到经核验的成品。用户无需安装 Python、运行命令或打开外部浏览器。关窗前明确显示下载能否继续，重开能找到原任务。CLI 与 MCP 继续共用同一本地账本。

| 决策 | 范围与退出条件 |
| --- | --- |
| 桌面 | 推荐 Tauri v2 托管系统 WebView，Python Sidecar 以 PyInstaller onedir 分发。优先验证窗口、受控回环、退出和非 C 盘写入，再做安装器。首批派 **A + B**，工单见第 5 节。 |
| 发版 | 三个原生产物分别构建和签名。v0.9 可逐架构内部验证，三端全部通过才发布完整 v1.0。任一架构缺证据时保留候选，禁止换标签充数。 |
| 体验 | v1.0 纳入 [09 审计](09-legacy-ux-audit-and-optimization-plan.md) 的 P0。v1.1 交付单稿探索、跨源篮、补缺与逐轨选择。P2 按样本和平台放行。Demo 完成且项目经理确认余量后再组织体验和性能迭代。 |
| 订阅 | **Phase 2 保持冻结，建议从承诺路线图删除自动监控。** 仅保留用户主动核对当前列表与本地库的需求假设。禁止建表、写订阅代码或预埋调度。 |

## 1. 基线与阻断项

[W1 验证记录](10-integration-verification-report.md) 在 Windows 上记录 129 项 pytest、Ruff、9 个 JS 语法检查、真实回环和 Chrome 联调通过。联调用替身处理扫码上游和 Worker 启动。**用户已亲自完成下载验证**，现有 Demo 沿用该结论。新安装包、真实桌面 WebView、冻结进程树、两种 Mac 和全程写入追踪按第 6 节核实。下文为工程方案与验收目标，耗时和预算均为估算。

- [08 分发 ADR](08-packaging-and-distribution-adr.md) 的选盘、目录分发、角色冻结和安全边界继续适用。其“无 HTTP 入口”已过时。[项目声明](../pyproject.toml) 已直接依赖 Starlette、Uvicorn，[Web 入口](../src/kilidown/entrypoints/web/__init__.py) 已提供 `create_app(client, root)`、JSON 和 SSE。现有 `serve()` 拒绝端口 0，启动前打印 URL。桌面单独持有监听套接字。
- 当前 `guard` 接受任意数字回环端口和缺省 Origin，GET `/api/bootstrap` 可取写令牌。[前端连接器](../web/js/api.js) 在首次超时、网络失败或 404 时可回退演示。桌面必须先鉴别实例、保护读取与写入，断线显示重连与诊断，禁止进入演示或自动重放写请求。
- [锁文件](../uv.lock) 有 yutto 与 curl-cffi 的两种 Mac wheel，`pywin32` 已有 Windows 条件。核心仍直接导入 Win32，`tests/conftest.py` 在收集前就导入 Vault。macOS 无法靠增加 matrix 或跳过两个测试文件解决。仓库版本仍为 0.1.0，发布标签必须与届时包版本一致。
- [下载器](../src/kilidown/adapters/downloaders/__init__.py) 写死 `C:\ffmpeg\bin`，`binary()` 对其他工具假定解释器旁有 EXE。[Vault.credentials()](../src/kilidown/adapters/auth/__init__.py) 仍生成短时明文 TOML 或 Netscape 文件。两个问题都阻断正式分发，后者还阻断新包登录态放行。现有安全测试只用合成值，须随凭据改造改验内存传递。

## 2. 桌面客户端

### 2.1 方案裁决

| 路线 | 下载体积与启动 | 杀软、两端成本与写入隔离 | 决策 |
| --- | --- | --- | --- |
| Tauri v2 + Python Sidecar | 系统 WebView 加 Rust 宿主、Python 目录和媒体工具。增加一次进程启动和握手，可先显示本地启动页。 | 需 Rust、Win WebView2、Mac WKWebView 三套联调。可在 Python 与 WebView 前校验卷、设置环境并限制命令。宿主、子程序、安装器均须签验，子进程仍可能受拦。 | **首选**。桌面控制面小，权限和业务生命周期清晰，复用现有 Web UI 与 Python 内核。 |
| pywebview + 同进程本地回环 + onedir | 复用 Python 启动，少一个业务进程。仍要加载 Python、平台桥接、WebView 和媒体工具。 | 先核实 3.14.6 的 Windows 桥接和 macOS PyObjC 冻结。主线程跑 GUI，另起服务线程。崩溃同域，Python 启动前隔离仍需原生引导。macOS 的请求事件只覆盖主文档，无法照搬逐请求注入。 | Tauri 集成成本超预算时做等价样包。需重新验证会话引导、导航和缓存，不能靠公开 bootstrap 过渡。 |
| PyInstaller onedir + Python 原生小窗 | 目录直接加载，免每次临时展开。若用 Tk 等自绘全套业务界面，增加 UI 依赖和双份交互维护。 | 单目录便于逐文件验签和定位漏包，冻结引导器仍需测误报。单靠冻结无法提供 WebView、选盘前隔离和完整桌面流程。 | 采用其**打包方式**。原生小窗仅适合维护和故障诊断。排除 onefile、UPX 和默认浏览器主入口。 |

同一设备、同一工具包与锁，分别记录压缩量、安装量、临时峰值、首屏和首次可提交时间、空闲 RSS、退出残留。每架构分冷暖各 20 次给中位数和 P95，另列首次联网信誉检查、Defender 隔离和 Gatekeeper 结果。建议先以首屏 P95 ≤ 3 秒、可交互 ≤ 8 秒为评审目标，超时分析引擎预加载和扫描；无实测前不承诺 MB、秒数或误报率。任一受管写入越界、引擎泄密或成品被隔离均阻断放行。

依据 [Tauri 外部二进制](https://v2.tauri.app/develop/sidecar/) · [WebView 数据目录](https://v2.tauri.app/reference/javascript/api/namespacewebview/) · [pywebview API](https://pywebview.flowrl.com/api/) · [PyInstaller 运行模式](https://pyinstaller.org/en/stable/operating-mode.html)。

### 2.2 进程与信任边界

```mermaid
flowchart LR
    User["双击 Kilidown"] --> Host["Tauri Rust 宿主<br/>选盘、验签、单实例"]
    Host --> View["内置 WebView<br/>只加载本地前端"]
    View -->|"限定操作 IPC"| Host
    Host -->|"私有管道启动与退出"| Server["Python Sidecar<br/>Uvicorn + 外层鉴权"]
    Host -->|"127.0.0.1 动态端口<br/>带会话的 JSON 与 SSE"| Server
    Server --> API["现有 Starlette 路由"]
    CLI["CLI / MCP stdio"] --> APIClient["共享 Client 业务层"]
    API --> APIClient
    APIClient --> DB[("SQLite WAL / 授权根")]
    APIClient -->|"按需启动"| Worker["独立 Worker<br/>锁与租约"]
    Worker --> DB
    Worker --> Engine["受控引擎进程树<br/>yutto 或 yt-dlp"]
    Engine --> Tools["ffmpeg / ffprobe"]
    Worker --> Output["同卷暂存、核验、排他发布"]
```

1. **首次启动。** `desktop/src-tauri/src/main.rs` 在创建 WebView 前验证安装清单、卷和数据目录，锁按当前用户与数据根区分。重复启动聚焦已有窗口，锁归属不明时报错。首次选择根、空间预检、缺运行时和修复入口用原生对话框。Windows 缺 WebView2 时显示依赖说明，严格模式禁止静默安装到系统盘。macOS 从签名应用包启动，写入独立用户数据目录。
2. **资源。** 构建把 `web/index.html` 放到前端根，`web/js/`、`web/styles/`、`web/art/` 映射至 `/static/` 下同名目录，`assets/brand/` 按实际引用收集。使用显式清单，排除 demo、mock、源码和用户文件。CSP 只开本地脚本、样式、必要 IPC 与图片 data URI，外链封面先用占位，后续只允许受控取图。拒绝远程导航、弹窗、通用 shell、任意文件与 URL 调用，生产关闭调试。
3. **握手。** Rust 以绝对路径启动固定角色，生成 32 字节随机秘密，仅经匿名 stdin 管道发一帧 `{v:1,secret,instance}`。子进程独占预绑定 `127.0.0.1:0`，把同一 socket 交给单进程 Uvicorn，关闭 reload、代理头、访问日志。服务可接受连接后 stdout 只回 `{v:1,instance,port,pid}`，stderr 脱敏。宿主校验子进程身份、协议和端口，再带 `X-Kilidown-Session` 探测 `GET /api/health`，校验信封、SQLite 和依赖状态。10 秒无就绪则回收本实例并给出重试。缺工具时仅进入诊断。
4. **业务桥。** `desktop/src-tauri/src/bridge.rs` 只接受主窗口和白名单操作、校验方法、路径参数、长度和超时。固定目的地、本机直连、禁止代理和重定向。Sidecar 外层 ASGI 逐次核验秘密与精确 Host，写操作强制本实例 Origin；无会话的 bootstrap、health、列表和 SSE 全部拒绝。Rust 获取 bootstrap 后私存 CSRF，写入时附 `X-Kilidown-Token`，剥离返回中的令牌。桌面 transport 复用 `web/js/api.js` 的信封语义，连接状态由桥提供，浏览器入口保留原 CSRF 契约。桌面服务会话和 CSRF 令牌禁止出现在 JS、URL、参数、环境、日志、磁盘。SSE 按 job 和窗口绑定，离开取消，失败回退已有只读轮询。
5. **退出。** 关窗时区分“继续已提交任务”“暂停后退出”和“返回”，受限宿主按 `background_guarantee` 告知风险。先停收、断 SSE、撤销会话，管道 stop 或 EOF 触发关闭，3 秒超时仅回收自有 Sidecar。Worker 单独持有锁，活动任务和引擎由它管理，空闲 30 秒退出。禁用会在关窗时连带杀掉独立 Worker 的整树回收。异常重开以 job_id 或提交键对账；启动页、业务页、崩溃重连均不得重复入队。

### 2.3 文件、角色与凭据

- **Windows 严格模式。** 安装根示例 `D:\Kilidown\versions\<版本>`，数据根 `E:\KD`。首次启动前设置 `KILIDOWN_HOME=E:\KD\state`，显式配置 `config.toml` 的 `roots.default`，另设 `tmp`、`logs`、`webview` 和 `downloads`。按最终句柄、卷身份和 ACL 复核本地固定 NTFS；拒绝 C 盘、联接、重解析点、越界硬链接、网络盘和失效路径。启动器显式设置 WebView2 用户数据目录（UDF）、cwd、TEMP/TMP/TMPDIR、AppData、用户目录、XDG、SQLite 临时存储、工具缓存，子进程沿用 `core/template.py:local_environment()` 并复核。无有效目标即停止。按需加载 Windows 系统 DLL，禁止宿主 PATH 选引擎。[WebView2 UDF](https://learn.microsoft.com/en-us/microsoft-edge/webview2/concepts/user-data-folder)
- **macOS。** 建议状态放用户专属 `~/Library/Application Support/Kilidown/` 的本地 APFS，输出由用户选定，拒绝越界链接和非法挂载。WKWebView 用非持久或独立数据存储，记录系统管理位置。卷大小写、Unicode 等价名称和已有 NOCASE 索引按更严格冲突处理。两端分片与发布暂存均在目标根 `.kilidown-tmp/`，只做同卷排他提交。
- **验证责任。** Windows 从引导到卸载用 ProcMon 追踪宿主、WebView、CLI/MCP、脱离的 Worker、引擎和维护程序，跟踪文件放非 C 盘。覆盖故意从 C 盘 cwd 启动、首次扫码、4K、强杀、满盘、拔盘、升级回滚。受管进程在授权根外的创建、写、映射、改名、删除和回退尝试均为 0。系统管理的预取、Defender、DPAPI 与事件单列，承诺限于受管进程。Mac 以文件活动跟踪复验同一边界。安装器若在选盘前越界，降为已验签目录 ZIP 并重新验证。
- **冻结。** 为 `core/spawner.py`、`adapters/downloaders/__init__.py`、`adapters/downloaders/yutto_cli.py`、`core/client.py:doctor()` 建统一角色解析。保留开发态解释器路径，冻结态只允许 server、CLI、MCP、worker、gate、engine、probe 等固定角色，拒绝任意 `-c` / `-m`。Rust 用 `externalBin` 收带目标三元组后缀的启动文件，onedir 的依赖树另按相对布局收齐，尤其验证 Mac 包内可执行代码目录、动态库路径和签名。若重排破坏加载，改由固定启动文件定位完整签名子包。MCP stdout 只输出协议。继续先绑定 Job 再放行引擎。
- **凭据。** 仅扫码。Windows 当前用户 DPAPI + 创建时受保护 DACL，核验所有者与 ACE；macOS 用非同步 Keychain，拒绝明文后端，拒访时提示解锁或重新扫码。按账号 generation 隔离，登出使旧任务失效。引擎包装器通过限定继承管道在内存注入，禁止回写 Cookie，无法满足就关闭该登录态能力。合成标记验证强杀、回写、日志、DB/WAL、MCP 和临时目录，禁止明文凭据、`chmod` 伪安全、浏览器 CDP 一键导入、`shell=True`、`0.0.0.0` 或 IPv6 通配监听。[Apple Keychain](https://developer.apple.com/documentation/security/using-the-keychain-to-manage-user-secrets)

## 3. Windows 与 macOS 交付流水线

### 3.1 工作流和门禁

```mermaid
flowchart TD
    A["PR / 主干 / 手动 / 受保护 v 标签"] --> L["锁、Ruff、Node、打包配置"]
    L --> W["Windows x64"]
    L --> M["macOS arm64"]
    L --> I["macOS Intel x64"]
    W --> T["各自原生 pytest、宿主与冻结冒烟"]
    M --> T
    I --> T
    T --> P["同一 SHA 三份候选、清单与 SBOM"]
    P --> S["受保护环境签名、公证、再验"]
    S --> Q["干净机安装、播放与写入证据"]
    Q --> R["校验三份最终摘要后发布草稿"]
```

| 目标 | runner 候选与强制探测 | 产物与验收 |
| --- | --- | --- |
| Windows x64 | `windows-2025`，校验 AMD64、Python 64 位、工作区非 C 盘固定 NTFS，MSVC 目标 `x86_64-pc-windows-msvc` | `Kilidown-<v>-windows-x64.zip`，通过选盘门禁后另发用户级安装 EXE。核 PE、WebView2、DPAPI、Job、CLI/MCP。 |
| macOS arm64 | `macos-15`，校验 `uname -m=arm64` 和解释器原生架构，目标 `aarch64-apple-darwin` | `Kilidown-<v>-macos-arm64.dmg`，内含签名 `.app`。核所有 Mach-O、Keychain、WKWebView、原生混流。 |
| macOS x64 | `macos-15-intel`，校验 `uname -m=x86_64`，目标 `x86_64-apple-darwin` | `Kilidown-<v>-macos-x64.dmg`，同等原生测试。Intel 镜像撤离时换受控、可销毁的原生 Intel runner，缺机阻断该架构。 |

runner 标签为配置候选，首次派跑前从 [GitHub runner 清单](https://docs.github.com/en/actions/reference/runners/github-hosted-runners) 核实仓库可用性和退役公告。不要把 `latest` 当架构，不靠 Rosetta、跨编译或只合并宿主就宣称 Universal。系统最低版本取 Python、WebView、原生扩展及工具实测交集，另在最低支持版本复测。

1. **`.github/workflows/ci.yml`** 接 `pull_request`、集成分支与主干 push、`workflow_call`。只读 `contents`，固定外部 action 完整提交 SHA，禁用 checkout 持久凭据，取消同 PR 旧运行。矩阵 `fail-fast: false`，任何必需项失败或缺席均阻断，禁用 `continue-on-error` 掩盖。外部 PR 禁用签名材料及持久自托管机。[GitHub 工作流加固](https://docs.github.com/en/actions/reference/security/secure-use)
2. **当前门禁。** 三端安装锁定 uv、标准 CPython 3.14.6 和 Node 24，预设工作区临时目录。运行 `uv lock --check`、`uv sync --locked`、`uv run --locked ruff check .`、`uv run --locked ruff format --check .`、逐文件 `node --check`。Windows 全量 `uv run --locked pytest -q -ra`，含真实本地混流、续传与 MCP。现阶段须用已配双工具的隔离测试机，只读现有固定位置，托管机缺工具明确失败。R0 后从校验过的工具包供给，禁止 CI 往 C 盘补文件。Mac 在移植前仅运行明确命名的静态和打包契约作业 `uv run --locked pytest --noconftest -q tests/test_packaging_config.py`，该文件限标准库与开发依赖，禁导入应用。另设发布阻断检查 `native-ready`，收集未通时明确失败。
3. **平台适配合入后。** M1–M5 全过才将两种 Mac 切为完整 `pytest -q -ra`，禁止绕开 conftest 或整模块跳过。按用例标注平台专属测试并要求对应另一端覆盖、核对收集清单。三端执行 `cargo test --locked --manifest-path desktop/src-tauri/Cargo.toml` 与无头桥接测试。Node 缺失或现有 JS 测试 skip 视为失败。缓存键含系统、架构、工具链与锁摘要，禁缓存 home、凭据和待签产物。
4. **`.github/workflows/package.yml`** 接手动内部构建或受信 release 调用，依赖同一 SHA 的 CI。按平台锁冻结工具、hooks 与 Rust，显式收集 `kilidown` 版本元数据、yutto 原生核心、biliass、curl-cffi、Pillow、证书、动态提取器、MCP 和系统桥接。依次生成 onedir、宿主、完整目录包。隔离 PATH、移走源码依赖，在新目录跑 `doctor --json`、MCP 握手、受保护 health、合成样本混流、退出及端口复查。校验动态库架构与加载位置、`sqlite_source_id()`、`safe_sqlite()` 和发行清单一致。产出唯一架构名、Git SHA、工具摘要、许可、SBOM、冒烟与校验和。
5. **`.github/workflows/release.yml`** 仅受保护 `vX.Y.Z` 标签且版本、来源 SHA、三架构清单完全匹配才可进入签名环境。按版本互斥且禁中途取消。签名 job 不运行 PR 脚本，优先短期身份，受限证书只在临时钥匙串或托管服务使用。签名后重算最终摘要、验签并复跑冒烟，人工证据绑定最终摘要。仅发布 job 给 `contents: write`，按同一标签续传草稿，摘要冲突即停，已发布资产禁止覆盖。任一门禁失败均保留私有诊断，禁止公开半套。今晚只写脚手架与本地校验。

### 3.2 媒体供应、签名和维护

| 项目 | 内测边界 | 正式成本和责任 |
| --- | --- | --- |
| Windows | 未签或自签仅供隔离测试，按指纹核验。禁止要求用户安装私有根、关闭防护。 | 发布负责人选择具备资格的托管签名或公开可信代码证书，预算单列身份审核、订阅或硬件密钥、时间戳、CI 与误报处理。自有 EXE/DLL 和最终安装器用 Authenticode + 可信时间戳，`signtool verify /pa /all`。证书不保证 SmartScreen 免提示，隔离需停发复核。[微软说明](https://learn.microsoft.com/en-us/windows/apps/package-and-deploy/smartscreen-reputation) |
| macOS | 两架构均可本机 ad-hoc `codesign -s -` 验证加载。自签与 ad-hoc 均无公开 Developer ID 信任。 | 预算 Apple Developer Program 年费，按 99 美元/年作立项估算，实际地区价格和资格以申请页为准，另计双架构 runner、真机与公证维护。由内到外签 Mach-O、框架、Sidecar、主 app 和 DMG，Developer ID Application、Hardened Runtime、最小 entitlement 与时间戳，`notarytool submit --wait`、`stapler staple`、`stapler validate`、`codesign --verify --deep --strict`、`spctl --assess --type execute`。公证失败阻断。[会员](https://developer.apple.com/programs/enroll/) · [公证](https://developer.apple.com/documentation/security/notarizing-macos-software-before-distribution) |
| ffmpeg / ffprobe | 同源、同架构、同构建两件套，固定版本、长度、摘要、编译配置、来源。测试覆盖缺件、错架构、损坏、实际 2160p 混流和深检。 | 先审每一构建的再分发、许可、公告及对应源码义务，合格后随包离线提供。未获准则改为用户显式导入已验证工具包，缺件时禁用相关操作，禁止无提示联网或 PATH 猜测。[FFmpeg 许可](https://www.ffmpeg.org/legal.html) |
| yutto / yt-dlp | 复用 `uv.lock` 的 2.3.1 / 2026.12.12，经固定包装角色调用，禁读全局配置、插件和引擎自更新。 | 清单绑定核心协议、断点格式与架构。仅用户触发的整包升级或离线导入，验证签名、摘要、反降级、解包边界与原生导入。活动任务锁定旧版本。许可与安全补丁由发布负责人复核。 |

无签名预算时止于内部候选。每次构建记录三种 runner 用时、重试、存储和公证等待，用实际账户费率估算月费。升级先取维护锁、排空 CLI/MCP/Worker，SQLite 在线备份并验证，安装到新目录，自检和迁移成功再切换。失败恢复对应快照，开放新写入后禁止回灌旧快照。卸载按清单精确移除程序，默认保留状态及成品，清凭据需单独选择。

### 3.3 发布阻断项的工作区

以下每个编号对应一个独立分支 `v1/<编号>`。表中 `K/` 全称 `src/kilidown/`。目录所有权包含其下全部文件，后续交接仅在上游工作区完成并合入后发生。每张卡另独占 `tests/test_<小写编号>.py`，如 M2 对应 `tests/test_m2.py`，在第 5 节通用门禁外执行 `uv run --locked pytest -q tests/test_m2.py`，其余卡替换编号。表中“后”要求基于依赖合入后的新 SHA 创建工作区，同名文件依次交接。各卡不得为验证尚未移植的端临时伪造平台模块。平台卡需分别在 Windows 和原生 Mac 运行，Mac 移植前的独立平台测试通过 `--noconftest` 收集。

| 编号 / 依赖 | 独占写路径 | 交付与反例 |
| --- | --- | --- |
| R0 / A 后 | `K/adapters/downloaders/__init__.py`、`K/adapters/downloaders/tools.py`、`scripts/packaging/tools.lock.json`、`.github/workflows/ci.yml` | 双工具按受信清单与绝对路径解析，CI 与 doctor 共用。测试错架构、恶意 PATH、摘要不符、缺件。开发态保留旧合法只读安装的显式迁移路径，发行态只认清单。 |
| M1 / 独立 | `K/core/template.py`、`K/core/batch.py`、`K/ports/volumes.py`、`tests/test_workspace.py` | 延迟平台导入，卷、路径、符号链接、保留名和受限 Manifest 验证，补 Mac 盘、路径改指和越界用例。 |
| M2 / M1、U4 后 | `K/adapters/storage/sqlite_store.py`、`K/core/integrity.py`、`K/adapters/postprocess/__init__.py`、`tests/test_integrity.py` | APFS 本地卷、WAL 安全版本、文件描述符身份和前后状态复核。无法证明稳定则重算或报变化。Mac 用排他发布原语，拒绝普通 rename 覆盖竞态。并发抢占、缓存失效和发布中断回放。 |
| M3 / M1、R0 后 | `K/core/spawner.py`、`K/adapters/downloaders/__init__.py`、`K/ports/processes.py`、`tests/test_ledger.py` | 收敛文件锁、受限宿主、子进程参数和闸门。Mac 独占锁、独立会话与引擎进程组、父管道断开清理。验证十入口竞争、引擎孙进程、暂停、强杀和 30 秒边界。 |
| M4 / M3 后 | `K/adapters/auth/__init__.py`、`K/adapters/auth/keychain.py`、`K/adapters/downloaders/__init__.py`、`K/adapters/downloaders/yutto_cli.py`、`K/adapters/downloaders/yt_dlp_cli.py`、`tests/test_security.py`、`tests/test_media.py` | 两端密钥存储和内存交接，验证拒访、换用户、注销、管道提前断开及两引擎禁落盘。Mac 签名 helper 身份变化要实测 Keychain 访问。 |
| M5 / M2、M4、U1、U2、U3 后 | `K/core/client.py`、`K/entrypoints/web/__init__.py`、`tests/conftest.py`、`tests/test_interfaces.py`、`.github/workflows/ci.yml` | 去除 pywintypes、CREATE_NO_WINDOW 和 DPAPI 文案的跨端假设，按实际目标卷算空间。三端全量收集、doctor 与原生测试转必需。 |
| R1 / M5、B 后 | `K/core/roles.py`、`K/core/spawner.py`、`K/core/client.py`、`K/adapters/downloaders/__init__.py`、`scripts/packaging/backend.spec`、`scripts/packaging/freeze.lock`、`scripts/packaging/roles.py` | 锁定冻结工具与 hooks 的版本和摘要，固定角色、冻结资源和源码双模式，首次无宿主 Python 下验证无递归、无任意脚本执行、stdio 正常、断线可恢复。 |
| S1 / B 后 | `desktop/src-tauri/`、`desktop/stage_ui.py`、`web/js/api.js` | 按第 2 节做真实 Tauri 窗口与传输适配，显式开发入口只允许指定构建。编译缓存放工作树 `.kilidown-tmp`，用 `CARGO_TARGET_DIR` 指定，工具链和包缓存仅用已配置的非 C 盘目录。测试错误 origin、任意命令、演示回退、SSE 退订与崩溃重连。执行 cargo test，真窗验证四视图。 |
| R2 / R1、S1 完成 P0 接线、A 后 | `scripts/packaging/assemble.py`、`scripts/packaging/smoke.py`、`scripts/packaging/sign.py`、`scripts/packaging/installer/`、`.github/workflows/package.yml`、`.github/workflows/release.yml`、`desktop/src-tauri/tauri.conf.json` | 产出三架构目录包、Windows ZIP 和两种 DMG，选盘引导通过后再加 EXE。接通签名与公证、缺签拒发、清单验证和维护回滚。第 6 节 QA 通过才可将候选转正式。 |

## 4. 正式体验 Roadmap 与拆单

以 [09](09-legacy-ux-audit-and-optimization-plan.md) 的最小反例验收。P0/P1/P2 是体验优先级。工程阶段 Phase 2 始终冻结。今晚 A–F 见第 5 节，其余卡按下图识别主依赖，精确前置以各表为准。**每个并行组的共享入口只交给一名集成人**。表中分支、K 路径、独占测试与命令沿用 3.3。P1、P2 的产品接线分别从对应版本基线顺序推进，先完成当前 Demo。新增 JS 用 Node 测行为。在接入口前放 `web/features/<模块>/` 独立测试，接入时将所需目录加入 `desktop/stage_ui.py` 与 `web/demo.py` 的静态清单，确保 `/static/features/` 可达。避免在 `web/js/` 放无入口模块而触发现有静态引用回归。

```mermaid
flowchart TD
    A["A CI"] --> R0["R0 工具解析"]
    B["B 桌面 Sidecar"] --> S1["S1 原生窗口与桥"]
    C["C P0 规格与范围"] --> U1["U1 路径预览"]
    C --> U2["U2 进度、失败与重试"]
    U4["U4 失败阶段证据"] --> P0
    F["F 资产状态"] --> U3["U3 核验结果"]
    U1 --> U3
    U1 --> P0["P0 交互集成"]
    U2 --> P0
    U3 --> P0
    R0 --> Mac["M1–M5 双端适配"]
    P0 --> Mac
    P0 --> Bridge["S1 补接 P0 动作"]
    S1 --> Bridge
    Mac --> Pack["R1 / R2 角色冻结与打包"]
    Bridge --> Pack
    Pack --> QA["QW / QA / QI 实机放行"]
    D["D 篮模型"] --> D1["D1 草稿"]
    E["E 探索元数据"] --> E1["E1 分页与导航"]
    D1 --> D2["D2 预览"]
    E1 --> D2
    U1 --> D2
    F --> D2
    D2 --> D3["D3 冻结提交"]
    F --> F1["F1 定位"]
    F --> F2["F2 仅补件"]
    Pack --> F2
    D3 --> Join["J1 API / J2 UI 单写接线"]
    E1 --> Join
    F1 --> Join
    QA --> Join
    QA --> T1["T1 轨道证据"]
    T1 --> T2["T2 选择约束"]
    F2 --> T2
    T2 --> Join
```

### 4.1 P0 · v1.0 发版前

| 工单 / 依赖 | 独占写路径 | 验收 |
| --- | --- | --- |
| C / 立即 | 见第 5 节 | 区分宣称、返回、可选、成品四层证据，分 P 范围和静态试跑。 |
| U1 / C 后 | `K/core/client.py`、`web/js/workspace.js`、`web/js/model.js` | 沿用现有 inspect 返回默认预设的样例目录，切换预设或模板后清除失效样例。复用 `K/core/template.py:render` 与现有 preset 快照，未探测值标待定。离线试跑保持零上游请求，若缺元数据只显示模板与根。以长中文、同名不同 P、非法路径和最终路径变化验收。 |
| U2 / C 后 | `K/entrypoints/web/__init__.py`、`web/js/jobs.js`、`web/js/app.js`、`tests/test_web.py` | 渲染 `stage`、可选 `error.failed_stage`、下载字节、估计总量、实际状态、错误码与 `next_retry`，无可靠 ETA 显示未知。完成比例含失败和取消，终态同时显示成功、失败、取消数。区分等待自动重试与需手动处理。新增受 CSRF 保护的 `POST /api/jobs/{job_id}/retry_failed`，仅终态允许，先刷新汇总并确认“重试失败 X 项及已取消 Y 项”，调用既有 Client.control。回归点击两次、过期状态、冷却、保留成功项和 SSE 断线。 |
| U3 / F、U1 后 | `web/js/archive.js`、`web/js/ui.js`、`K/core/client.py` | 调用 F 的判定函数，消费真实 `entries[].assets` 与 `diagnostics[].reason`。按 archive_id 展示核验时刻、主件和异常项，区分已记录、暂不可访问、缺失、内容变化、流异常及检查复用。库中没有目标清单时只声称已登记资产的结果。重查、切页、迟到响应与字幕单件回归。 |
| U4 / 独立，M2 前完成 | `K/adapters/storage/sqlite_store.py` | 当前 `Store.finish()` 把 stage 改成终态。事务内先读取当前阶段并写入原错误 JSON 的可选 `failed_stage`，保留终态与退出码，旧记录缺值显示未知。回归下载中失败、发布中断与重试清错，禁止记录敏感内容。 |

U1、U2、U4 可并行。U1 交接后 U3 接手 Client。合入后由 S1 所有者将新增操作纳入 `desktop/src-tauri/src/bridge.rs` 并按第 6 节核验变更覆盖范围。现有 Web 路由仅允许 pause/resume/cancel，CLI 重试会同时重排 cancelled。U2 首版保留该语义，后续精准重试另按选择集受理。禁止仅改按钮文案让用户误以为取消项会保留。

### 4.2 P1 · v1.1

| 工单 / 依赖 | 独占写路径 | 接口与具体验收 |
| --- | --- | --- |
| E1 / E 后 | `K/adapters/bilibili/collections.py`、`K/core/explore_pages.py`、`web/features/explore/` | 提取单页读取并让既有 `listed()` 复用。按 mid 拉同 UP，一次一页，支持关键词和日期，100 页硬限、重复页拒绝。独立导航组件保存页、滚动、筛选与勾选，P3 → 合集另一稿 → 同 UP → 返回 P3 仅粘贴一次、零 job。 |
| D1 / D 后 | `K/adapters/storage/basket.py`、`web/features/basket/` | 每用户 home 私有草稿文件，限定类型、大小和版本，独占锁内复核 revision，同卷原子替换。断写恢复上一完整草稿，多窗口旧版本报冲突。抽屉支持移除来源、撤销、清空、全选本页或全部筛选、反选、仅未完成、保留单项例外。 |
| D2 / D1、F、U1、E1 后 | `K/core/basket_preview.py`、`K/core/targets.py` | 用户显式解析选中叶子，复用节流、模板、预设与身份规则。预览绑定篮版本、账号代次、根、配置、cid、来源上下文、资产结果和计划摘要。模板含 collection 先逐来源渲染；同一输出兼容才并集，变体保留，同路径异策略阻断。未解析行单列，变化后旧预览失效。 |
| D3 / D2、M2 后 | `K/core/basket_submit.py`、`K/adapters/storage/basket.py` | 用既有 `Store.submit` 入队，服务端根据受信快照重建 `batch[index].options`，`inputs` 直接传有序 JSON 叶子 `{index,ref,cid,collection}`，绕开 `@expand`。锁内先持久化不可变快照和提交键，再提交并保存回执，崩溃后按原键与相同摘要对账。并发双击仅一 job，修改后新 revision；账号变更拒绝旧提交，P 对应 cid 漂移由 Worker 拦截并提示重选。 |
| F1 / F、M2 后 | `K/core/relocate.py`、`K/adapters/storage/relocate.py`、`web/features/relocate/` | 仅用户指定同根候选，以大小筛选、全哈希确认。零匹配保留原位置缺失，多份要求选择，原件还在标副本。确认时重验授权、活动任务、占用和指纹，事务更新资产及关联索引并清核验缓存。身份不变，整组失败回滚。 |
| F2 / F、M4、R1 后 | `K/core/repair.py`、`K/core/worker.py`、`web/features/repair/` | 明确附件限定模式，冻结原 archive_id、预设、主件摘要与选择集。执行前再验主件，丢失或变化立即停止；只向 `Sidecars.produce` 传缺项。删 ASS 留 XML 时本地生成，媒体引擎和视频字节均为 0。上游无字幕单列不可用，恢复不得覆盖已有异内容。 |
| T1 / C、R1 后 | `K/adapters/bilibili/__init__.py`、`K/core/track_options.py`、`web/features/tracks/` | 提取逐轨尺寸、分数帧率、编码与独立音轨证据，隐藏直链。严格默认；宽松按维度列损失和已授权顺序，刷新只在冻结范围内匹配。120 档 30 fps、缺 FLAC、可变帧率未知和 AAC 转码用例。 |
| T2 / T1、F2 后 | `K/core/worker.py`、`K/adapters/downloaders/__init__.py`、`K/schemas/__init__.py` | 版本化轨选择快照与能力表，同步断点和身份校验。两引擎不支持精确选择时明确阻断。换引擎、刷新后降档越界与旧任务回放。 |
| J1 / E1、D3、F1、F2、T2、R2 后 | `K/entrypoints/web/__init__.py`、`K/core/client.py`、`desktop/src-tauri/src/bridge.rs` | 唯一后端接线。新增 POST `/api/explore`、`/api/basket/{edit,preview,submit}`、`/api/library/{locate,repair}` 和 GET `/api/basket`，动作名逐个白名单。受控 JSON、revision 冲突 409、冷却 429、脱敏和桥接回归。禁止从前端接受目标绝对路径、播放直链或自填快照。 |
| J2 / J1 后 | `web/index.html`、`web/js/app.js`、`web/js/api.js`、`web/js/workspace.js`、`web/js/archive.js`、`web/js/mock.js`、`web/styles/console.css`、`web/demo.py`、`desktop/stage_ui.py`、`tests/test_web_ui.py` | 唯一前端接线，浏览、暂存、立即下载三动作独立。验证真实回环与桌面桥，覆盖导航返回、跨源抽屉、冲突刷新、补件、键盘操作与四视图回归。 |

**共同验收样例。** 单稿 P2、收藏夹同一 P2、UP 同稿 P3、合集另一稿共 4 次选择。目标与来源无关且策略兼容时得到 3 个目标。P2 完好、P3 缺封面、另一稿未下载，确认页为跳过 1、仅补封面 1、新下载 1。若模板改变最终路径则重新计数。500 输入、1000 展开项、每源 100 页、Manifest 2 MiB 的原限制继续生效，超限提示分篮。仅选失败项重试须新建显式选择集。

### 4.3 P2 · 长期验证池

| 工单 / 依赖 | 独占写路径 | 放行条件 |
| --- | --- | --- |
| H1 / T2 后 | `scripts/media/probe_matrix.py`、`K/adapters/postprocess/track_evidence.py` | 按架构、引擎和 MP4/MKV 记录授权样本输入/输出探测。8K 看尺寸，高帧率保留分数，HDR 看传递函数与元数据，DV 看 profile，Atmos 看对象证据，Hi-Res 看源轨与复制链；未知组合不宣称支持。 |
| H2 / H1 后 | `scripts/media/playback_matrix.py` | 真机播放器记录打开、首中尾拖动、音画同步、显色和音轨识别。区分可封装与实际播放，标明设备、软件版本及失败组合。 |
| X1 / F1、J1 后 | `K/core/move_archive.py`、`K/adapters/storage/move_archive.py` | 跨根先预演身份和索引映射、容量、目标冲突。新卷暂存复制、逐件哈希、排他提交、切换索引，保留原件。逐阶段断电回放，不产生两条活动身份。 |
| L1 / T2 后 | `K/core/worker.py`、`K/adapters/postprocess/__init__.py` | 以 kind、lang、format 对齐账本，旧未知语言需确认，仅中缺英补英，媒体零调用。 |
| N1 / E1 后 | `K/core/related.py` | 仅在有合规数据源时接受用户触发的一跳关联，空、失效、无入口分别返回；无来源继续搁置。 |
| V1 / T2 后 | `K/adapters/downloaders/limits.py` | 先用两引擎本地回环样本验证 MiB/s 限制、取消与恢复，接口冷却独立，未验证能力隐藏。 |

P2 先各自返回独立模块与测试。产品选中某项后由 J1、J2 的入口所有者按顺序接线，复跑 v1.0 放行集。

## 5. 今晚派发单与停机计划

### 5.1 给 medium Worker 的公共指令

本节六卡各用独立工作树，基座 **`integration/w1-trial-merge@e1a67db`**（完整 `e1a67dbc01a82d185c8c5fc9be01249c668d5e4a`），按卡片创建本地分支。后续卡使用 3.3 和第 4 节约定的依赖基座。每卡只写所列文件，既有文件其余部分保持兼容。缺公共入口时返回接口约定和阻塞点，由唯一所有者后续接线。只在各自工作树本地提交并回报 SHA、文件差异、验收命令实跑结果与缺项。禁止推送、发布、动共享 stash，公共锁、依赖和测试夹具仅允许表中明确指定的所有者修改。协调者在独立集成分支逐卡复查 `git diff --name-only e1a67db...HEAD`，同路径碰撞先退回拆分，再试合并和全量回归。

**所有卡的红线。** 本机项目、临时、缓存、日志、构建、测试和用户数据仅写授权非 C 盘工作区，禁明文凭据和真实账号测试。只用合成数据和本地回环，禁通配监听、命令拼接、`shell=True`、CDP 导入、`chmod` 安全宣称、Linux 构建、Phase 2 代码及表。保留已有 Job/租约、共享冷却、授权根、排他发布和严格 4K。任何卡不得通过删除或跳过基线测试转绿。

Windows PowerShell 在工作树根运行以下准备步骤。由协调者提供已安装的 uv、Node 24、3.14.6 解释器或本地缓存与经核验的开发工具，缺项如实记录。使用每树独立的 `.venv`，禁止写宿主用户目录。若解释器由 uv 管理，在重定向前记录其已核实的绝对路径并将下方 `--python` 值替换成该路径。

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
```

通用验收逐条查退出码，任何非零停止放行。包含 JS 的卡与集成人另跑逐文件检查。全量测试按树串行执行，避免共享 pytest basetemp。

```powershell
uv run --locked ruff check .
uv run --locked ruff format --check .
Get-ChildItem web -Recurse -Filter *.js | ForEach-Object {
    node --check $_.FullName
    if ($LASTEXITCODE -ne 0) { throw $_.FullName }
}
uv run --locked pytest -q -ra
git diff --check
```

### 5.2 六张互斥写集工单

**首发 A、B。** C–F 是可同基线并行的候选，Demo 完成且项目经理确认余量后再组织体验迭代。估时为单名 medium 在工具已就绪时的开发与本地验证时间，远端 runner 排队和人工验收另计。

#### A · P0-1 · 双端 CI 与打包契约｜`v1/ci-matrix`｜基座 e1a67db｜中，90–130 分钟

- 独占 `.github/workflows/ci.yml`、`.github/workflows/package.yml`、`.github/workflows/release.yml`、`scripts/packaging/targets.json`、`scripts/packaging/plan.py`、`tests/test_packaging_config.py`。仓库的 `build/` 忽略规则也命中 `scripts/build/`，故选 `scripts/packaging/`。
- 按 3.1 实现原生三目标、静态与 Windows 测试门禁、可调用构建计划和禁发保护。计划只输出目标、工具要求、预计文件与缺项；Mac 运行时、冻结器、签名和原生冒烟缺失时禁止产生正式包。验 workflow YAML 解析后的事件、权限、依赖、架构、产物唯一性和缺签阻断。给出 R0、M5、R2 接续点。
- 验收 `uv run --locked pytest --noconftest -q tests/test_packaging_config.py`，`uv run --locked python scripts/packaging/plan.py --all --dry-run`。另用无效目标验证非零退出。严禁生产 secrets、上传占位成功包和触发远端发布。本地检查与仓库实际 runner 状态分别汇报。

#### B · P0-2 · 桌面后端原型与生命周期｜`v1/desktop-sidecar`｜基座 e1a67db｜中高，110–160 分钟

- 独占 `src/kilidown/entrypoints/desktop/__init__.py`、`src/kilidown/entrypoints/desktop/__main__.py`、`desktop/probe_host.py`、`tests/test_desktop_sidecar.py`。
- 按 2.2 做可由 Rust 替换的最小宿主探针，启动 `python -m kilidown.entrypoints.desktop`，外层保护现有 `create_app()`，只开允许的 API。以隔离 home 做真实动态端口握手、health、bootstrap 和 jobs dry_run，再验证 stop、管道 EOF、超时、二次启动和端口释放。输出脱敏结果与进程证据；生产独立窗口由 S1 接手。测试中隔离真实 Worker，单测另证正常 Worker 不受退出清理影响。
- 验收 `uv run --locked pytest -q tests/test_desktop_sidecar.py tests/test_web.py`，`uv run --locked python desktop/probe_host.py --smoke`。错 Host、跨源、无会话 GET/SSE、缺 CSRF 写入全部拒绝。禁止抢空闲端口后重绑、外部浏览器、通用执行、按名称杀进程或记录令牌。

#### C · UX P0 · 规格、预览与记录语义｜`v1/ux-clarity`｜基座 e1a67db｜中，80–120 分钟

- 独占 `src/kilidown/core/client.py`、`web/js/workspace.js`、`web/js/model.js`、`tests/test_ux_clarity.py`。
- 保留旧调用者字段，Web inspect 标明所查 P，`already_archived` 展示“有记录·待核验”，`advertised_qualities` 与 `available_qualities` 分行，120 档仅标 4K 档位，缺帧率显示未知。显示登录要求与档位不可用原因，P1 返回不得套用全部 P。多 P 空选给 `1,3-5` 与有效上限。单项和批量离线预览都标“输入数、未展开、目标数待定”，禁止前端把试跑当成最终文件数。
- 验收 `uv run --locked pytest -q tests/test_ux_clarity.py tests/test_web.py tests/test_web_ui.py tests/test_batch.py`。覆盖声明 120 实返 80、字幕单件、指定 P3、清空范围、离线试跑零 job。禁止增加网络请求、弱化严格规格或把转码标成无损来源。

#### D · UX P1 · 跨来源篮纯模型｜`v1/basket-model`｜基座 e1a67db｜中，75–115 分钟

- 独占 `src/kilidown/core/basket.py`、`tests/test_basket_model.py`。
- 交付可序列化的篮、条目与来源，提供 add、remove_source、undo、apply_defaults 和按 revision 检查修改。记录顺序、BV 原大小写、P、可空 cid、类型化列表 ID、章节、标题与覆盖。未解析按来源和引用保留，已解析仅在目标策略一致时聚合，移除最后一个来源才删行。将真实解析、文件恢复与 API 交给 D1–D3、J1。
- 验收 `uv run --locked pytest -q tests/test_basket_model.py tests/test_batch.py`。测试 4→3、不同模板/根保留变体、旧 revision、重复添加、撤销、上限。禁建表、写盘、网络、创建 job 或保存 Cookie 与播放链接。

#### E · UX P1 · 单稿发现入口｜`v1/explore-single`｜基座 e1a67db｜中，60–100 分钟

- 独占 `src/kilidown/core/explore.py`、`tests/test_explore_single.py`。
- 注入既有 Bili 客户端，调用一次 `video_info`，同时返回当前 P、分 P、已确认的 ugc_season 章节和以 mid 构造的同 UP 动作。无选页多 P 等待选择，带 `?p=3` 高亮 P3。无系列 ID 只给已知入口，空结果、上游失败、无入口分开处理。导航与分页归 E1。
- 验收 `uv run --locked pytest -q tests/test_explore_single.py tests/test_batch.py`。验证 P 与合集共存、无 mid、重复标题、越界 P、冷却透传和零 job。禁止猜测系列、提前拉 playurl、绕过限速或枚举全空间。

#### F · UX P1 基础 · 增量核验与补件计划｜`v1/asset-state`｜基座 e1a67db｜中，90–130 分钟

- 独占 `src/kilidown/core/asset_state.py`、`tests/test_asset_state.py`。
- 输入同一 archive_id 的期望资产清单、已登记资产、可达性及现有 `verify_library` 报告，输出逐项状态、证据、时间、可否补件和本地派生/远程获取计划。用 kind、lang、format 区分，未登记的期望项要单列。主件未验证、访问失败、原位置缺失、哈希变化、来源不可用分别处理。F2 才执行补件。
- 验收 `uv run --locked pytest -q tests/test_asset_state.py tests/test_integrity.py tests/test_enhancements.py`。同大小替换、断盘重连、字幕单件、不同归档、旧记录无语言、XML 在而 ASS 缺。禁止把失联推断成删除、改账本、重新下载视频或覆盖文件。

### 5.3 三个交付波次

上海时间 2026-12-29 22:15 规划锚点至 **2026-12-30 06:55 硬停** 仅 8 小时 40 分。三个完整 5 小时窗口需 15 小时，额度重置点、已有余量和并行消耗未知。按“当前窗口余量、下一窗口、末段可用余量”滚动使用，窗口边界按项目经理实际看到的额度调整，不能假定有三轮满额。

| 时间 | 派发和合流 | 收缩条件 |
| --- | --- | --- |
| 22:15–01:00 | 第一波只派 A 与 B，独立运行。先合 A 再合 B，在集成树确认基线全量、真实回环和端口释放，记录工具链缺口。 | 如果启动较晚，以剩余时间重算。远端 CI 或签名缺条件时，交付可审计划、实跑证据和明确阻断。 |
| 01:00–04:30 | 第二波以已验 SHA 并发 R0 和 S1 的本地窗口薄切片。R0 仅打通可信工具解析，S1 优先双击、health、显示四视图、退出与断线。提前核验 Rust、WebView2、磁盘与非 C 盘工具缓存。 | 缺工具链则记录 S1 未验，优先补 B 反例和现有 Demo 回归。仅 Demo 完成且项目经理确认有余量后按 C → F → E → D 选卡，不挤占桌面主线。 |
| 04:30–06:55 | 第三波优先联调首屏、任务状态、关闭及残留。05:45 后停止新增功能，06:15 冻结集成，06:15–06:40 全量与脱敏证据核对，06:40–06:55 清理本轮自有进程、核对提交、交接。 | 每卡按耗时上界留回归时间。若额度只够两波，舍弃增量卡，保留最后验收。未完代码留独立本地提交，禁止在硬停前冒险合并或等待 CI 拖过停机点。 |

## 6. 验收证据与责任工作区

### 6.1 当前 Demo 与后续 P0

**下载验证已由用户亲自完成，当前 Demo 直接沿用此结论。** [10 原始记录](10-integration-verification-report.md) 保留其离线边界，真实 HTTP、SQLite、SSE 与 Chrome 已走通，扫码启动使用上游替身，Worker 启动使用替身，静态试跑无入队。用户实测单独记账，具体账号、引擎、档位和 OS 覆盖未逐项提供。Demo 无重复下载前置。安装包、签名、两种 Mac 与新冻结进程链仍待按平台核实。

以下用例用于**新包、发生变化的路径或尚无覆盖的场景**。对同一链路复用已有证据。真实账号只由持有人在完成凭据门禁的本机操作，CI 只用合成身份、授权本地样本和受控错误。工作区 `v1/QW`（Windows）、`v1/QA`（Mac arm64）、`v1/QI`（Mac x64）以 R2 同一候选 SHA 做只读验收，缺陷退到表内负责人；证据存在各自授权测试根，禁止随源码提交。

| 步骤 / 责任与依赖 | 操作及通过条件 | 证据 |
| --- | --- | --- |
| 1. 扫码与选规格 / M4、C、U1 | 新包访客启动，授权账号扫码确认、过期刷新、登出。输入含 P 的授权样本，核对 BV、P、cid、登录权益、目标规格、实返档、资产与目录。无 120 档时严格 4K 明确失败；离线校验不创建任务。 | 脱敏状态、规格页、范围与试跑前后 job 数。二维码、令牌、Cookie 和直链全部排除。 |
| 2. 提交与进度 / S1、U2、R1 | 确认一次得到 job_id，重复回执可找回。核对解析、探测、下载字节、核验、发布、完成。SSE 中断经轮询或重连继续，关窗重开仍指向原任务。总量未知时禁伪造 ETA。 | job_id、状态时间线、终态各项计数、重连前后快照。 |
| 3. 失败与重试 / U2、U4 | 用受控样本模拟超时、鉴权过期、磁盘不足、同名冲突与 412。展示失败阶段、可读原因、下一次尝试时间、处理动作。等待期重复点击不增加上游请求。恢复条件后确认失败和取消范围，成功项保留且无重复发布。 | 错误码、受影响计数、请求计数、重试回执、前后资产摘要。禁止对真实站点主动触发风控。 |
| 4. 实际文件与播放 / R0、R1、M2、平台 QA | 核对授权根下最终文件、字幕/封面等请求项与缺项原因。用随包 ffprobe 核音视频流、容器、时长、编码、尺寸，时长误差 ≤ max(3 秒, 3%)。严格 4K 按既有长边 ≥3840、短边 ≥1600，另记实际帧率。真机播放器打开、拖到中段和片尾，检查画面、声音及同步。 | 文件相对路径、字节、SHA-256、探测摘要、播放器与 OS 版本、首中尾结果。可播放判断须有实际播放记录。 |
| 5. 库检与恢复 / F、U3、M2 | 从 job 明细按 archive_id 找到同一资产。增量与深检分别核 `checked/hashed/reused/probed/diagnostics`。在隔离副本模拟同大小替换、附件缺失、根离线，显示对应原因；恢复后复查。相同请求再提交应跳过已核验主件。 | job、archive_id、asset_id 映射，前后哈希、异常分类和媒体增量字节。仅补附件的独立按钮随 F2 交付。 |

### 6.2 安装与退出矩阵

每条均记录候选 SHA、包摘要、OS/架构、签验结果、进程 PID、动态端口、启动和退出耗时。当前安装包状态均为**待核实**。安装和联网信誉提示在来源标记完整的实际下载件上验证。

| 工作区 / 前置 | CI 可证明 | 干净环境人工验收与证据 |
| --- | --- | --- |
| QW / A、B、S1、R2 与 Windows 签名件 | Windows runner 解包、PE 与签名检查、冻结 doctor、受保护 health、CLI/MCP、合成混流、停止后连接失败。 | 标准用户，无开发环境或预装媒体工具，非 C 盘安装/解压。验证缺 WebView2 提示、双击本地窗口、连上正确实例、四视图和写入跟踪。空闲退出后用 `Get-NetTCPConnection -State Listen` 核原端口无监听，`Get-CimInstance Win32_Process` 对照创建时间、路径与 PID 核宿主、Sidecar 和自有 WebView 子进程已退出。复测强杀、重开、升级、卸载和保留成品。 |
| QA / 同一 R2 的 arm64 签名公证件 | 原生 arm64 上验 Mach-O、签名、公证票据、导入、合成混流、health 和退出。 | 干净 Apple Silicon 机，从带隔离属性 DMG 拖入 Applications，弹出挂载卷后双击，核 Gatekeeper、WKWebView、Keychain、授权目录及本地服务。退出后 `lsof -nP -iTCP:<端口> -sTCP:LISTEN` 无监听，`ps -axo pid,ppid,command` 核自有进程已退出。复测崩溃与重新安装。 |
| QI / 同一 R2 的 x64 签名公证件 | 原生 Intel runner 复验 x86_64 宿主、Python、原生扩展、双工具、health 和退出。 | 独立 Intel Mac 无开发依赖，执行同一 DMG 安装、首次启动、本地服务、Keychain、实际播放、退出和 `lsof` / `ps` 核验。记录 Intel 机器与系统版本，禁止复用 arm64 结果。 |

关窗统一复验两种情形。空闲时 Sidecar 在约定 3 秒内停止，旧端口连接失败，旧会话失效。用户选择继续时窗口与端口仍释放，按保证范围保留唯一 Worker 及在途引擎，排空后等待 30 秒空闲期加 5 秒观察，确认无自有残留。操作系统共享服务按归属单列。不得通过批量结束同名进程制造通过结果。

**发布判定。** 继承 [06](06-implementation-roadmap.md) 的 G0–G4、T01–T11，与本章证据对齐。T07 收紧为引擎凭据全程无明文落盘，T12 随 Phase 2 冻结。CI 覆盖锁、接口、原生执行和合成故障；账号权益、特定播放设备、实际下载信誉、桌面观感及受管进程全程写入由平台 QA 签收。任何架构缺安装、签名、真实窗口或退出证据，发布清单标未验。

## 7. Phase 2 产品审计 · 只做决策

**建议砍掉 v1.x 自动订阅、后台轮询和自动入队承诺，Phase 2 继续搁置。** [05 的技术设想](05-monitoring-and-scrapling-comparison.md) 仅供历史查阅。永久排除浏览器 CDP 一键导入。禁止提前创建 `discovery_sources`、`seen_items` 等表、迁移或空接口，禁止常驻、计划任务、通知和订阅代码。第 3 节软件包维护由用户主动触发，与内容监控分开。

| 用户场景 | 真实收益 | PM 判断 |
| --- | --- | --- |
| 偶尔备份课程、收藏夹、单稿多 P | 主要成本是选错范围、重复下载和缺附件。归档完成后更新频率可能很低。 | P0 范围、可验证成品和 P1 增量复用先覆盖；持续检查会产生大量空请求。 |
| 定期整理多个收藏夹或连载合集 | 节约逐项对照时间，减少漏看，用户仍想决定目录、规格与容量。 | 将来优先评估手动“一键检查收藏夹/合集新增”，复用用户当次选择、显式展开和库内状态。 |
| 高时效、持续更新且用户经常离线 | 自动捕捉可能有价值，但个人电脑睡眠、断网、登录失效、盘离线时收益下降。 | 单独验证漏档损失和接受度。当前证据不足以承担后台交付与长期运维。 |

手动方案仅为需求假设，用户打开列表后显式检查，显示“本次列表中本地未归档、缺附件、已有记录待核验、身份待确认”，自行选择后才提交。没有历史观察基线时不能声称“自上次新增”，旧稿新收藏、置顶、换 P 和重复来源都可能影响结果。退出即结束，无订阅、历史游标、定时触发或后台通知。

**ROI 按增量评估。** 月收益约为每月主动整理次数 × 相对手动方案节约的分钟 × 用户时间价值，加可归因的漏档损失减少。扣除开发与双平台回归摊销、接口变更维护、误下清理、通知处理和账号风险成本。举例假设 10 个来源每小时查一次、每天开机 8 小时、每月 30 天，首屏已达 2400 次请求，手动每周各查一次约 40 次。若每周相对手动仅节约 3 分钟，月收益约 12 分钟。每周误收 5 个 2 GiB 项目，四周多占 40 GiB。均为情景算例，无真实留存、封号概率和付费数据，暂不承诺正回报。

后台请求会与手动下载争用共享冷却，带来验证码、账号限制乃至封禁风险。常驻增加电量、睡眠唤醒、登录密钥访问与崩溃恢复成本。满盘可能中断用户主动归档，置顶、移除重加和合集重排会制造噪音。双系统需要长期维护启动权限、升级、休眠与通知行为，且站点协议变化会放大支持成本。

仅在老板另行批准重新评审，且自愿访谈或手工使用日志连续四周显示高频用户仍反复漏档、手动核对成本显著、愿承担后台登录和磁盘预算，并具备明确维护负责人、可量化风险预算及退出机制时，再比较净收益。满足条件也只重开需求讨论，本轮无开发工单。
