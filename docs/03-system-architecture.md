# Kilidown 系统总体架构设计

> **文档角色**：状态机、事务边界、进程模型、存储表结构、安全防线与引擎适配的唯一权威规范（Single Source of Truth）  
> **核心不变量**：身份不改写、离线快受理、单调度短事务、发布可恢复、凭据不泄漏、授权不越界、风控可共享。

---

## 1. 五层六边形强解耦架构

Kilidown 采用 **Clean / Hexagonal（端口与适配器）** 分层。**L1 领域层保持零第三方依赖**，Pydantic v2 DTO 放在 **L2 应用边界层**供 MCP 与 CLI 共享。

```mermaid
flowchart TB
    subgraph L5["L5: Entrypoints 接入层（薄壳，互不耦合）"]
        MCP["stdio MCP Server\n(官方 mcp v2 MCPServer)"]
        CLI["Local CLI Open API\n(--json / --jsonl / --stdin)"]
        SCHED["[Phase 2] OS 计划任务触发器\n(kilidown subs sync)"]
        HTTP["[V3 预留] 127.0.0.1 HTTP API"]
    end

    subgraph L2["L2: Application / Core SDK 应用编排层（含 Pydantic v2 边界 DTO）"]
        SDK["KilidownClient（统一调用面）"]
        ORCH["BatchOrchestrator & JobService"]
        DISP["WorkerSpawner（Windows Job 检测 + 独立拉起）"]
        TMPL["TemplateEngine & PathGuard（root_id 白名单 + UTF-16 + 重解析点）"]
        RL["RateLimiter & SharedCircuitBreaker"]
        PUB["PublishJournal（staged->validated->publishing->committed）"]
        BUS["In-Process EventBus（仅进程内观察者）"]
    end

    subgraph L1["L1: Domain 核心域层（零第三方依赖：纯 dataclass / Enum / 状态规则）"]
        ENT["Entities: Job / JobInput / JobItem / Archive / Asset / Preset"]
        VO["Value Objects: MediaIdentity / ActiveWorkKey / FormatSpec / ErrorCode"]
        SM["State Machines: DesiredState / ExecutionStatus / PublishStage / BreakerState"]
    end

    subgraph L3["L3: Ports 端口契约层（纯 Protocol 接口）"]
        P1["DownloaderAdapter（含能力声明）"]
        P2["MetadataResolver（P1 扩集合分页）"]
        P3["AuthProvider（DPAPI + 扫码）"]
        P4["AssetPostProcessor（必需/可选分级）"]
        P5["TaskStore（原子受理/领取/发布事务）"]
        P6["[Phase 2] DiscoverySource"]
    end

    subgraph L4["L4: Adapters 可插拔适配器层"]
        A1["yutto 2.3.1 / yt-dlp 2026.12.12\n(+ P1 BBDownNext) + FFmpeg/ffprobe"]
        A2["BiliWebResolver\n(curl_cffi + 签名与 WBI 缓存 + direct 隔离)"]
        A3["Windows DPAPI 私有加密文件\n+ 扫码登录（无 CDP 导入）"]
        A4["Cover / SRT / Transcript 派生\n/ XML 弹幕 / JSON / NFO (+ P0.5 ASS/转码)"]
        A5["SQLite WAL Repository\n(隔离安全运行库 + autocommit 显式事务)"]
        A6["[Phase 2] BiliApi / Scrapling / RSS / JsonDrop"]
    end

    MCP & CLI --> SDK
    SCHED -.P2.-> SDK
    HTTP -.V3.-> SDK
    SDK --> ORCH & DISP & TMPL & RL & PUB & BUS
    ORCH --> L1
    ORCH --> L3
    L4 -.实现.-> L3
```

### 1.1 依赖方向铁律与源码目录树

- **L1（`domain/`）**：零第三方依赖（禁止 import Pydantic、MCP、Typer、SQLite、HTTP 客户端）。
- **L2（`core/`）**：承载应用用例、Pydantic v2 DTO（`core/dto.py`）、两步受理、发布状态机、风控协调与进程内 `EventBus`（**不承担跨进程可靠消息传递**）。
- **L3（`ports/`）**：纯 `Protocol` 接口契约，明确版本、必填/可空、异步与取消、超时、能力声明、返回物、错误分类与副作用。
- **L4（`adapters/`）**：所有外部工具、文件系统、DPAPI、SQLite、HTTP 与 WBI 签名组件。
- **L5（`entrypoints/`）**：薄壳协议映射。
- **Composition Root（`bootstrap/container.py`）**：唯一允许装配 L2 + L4 的位置。

```text
src/kilidown/
├── domain/                         # L1: 零第三方依赖
│   ├── models.py                   # 纯 dataclass 实体
│   ├── identity.py                 # BVID/AV 前缀规范化（保留原大小写载荷）、三类键
│   ├── specs.py                    # FormatSpec（拆分容器/编码/策略）、AssetSpec
│   ├── states.py                   # desired_state vs execution status/stage vs publish_stage
│   └── errors.py                   # 统一 ErrorCode / reason 子码 / CLI 退出码映射
├── ports/                          # L3: 纯 Protocol 契约
│   ├── downloader.py               # DownloaderAdapter + EngineCapabilities
│   ├── resolver.py                 # MetadataResolver（P1 扩集合分页）
│   ├── auth.py                     # AuthProvider（不含 WBI，无 CDP）
│   ├── postprocess.py              # AssetPostProcessor（required/optional 分级）
│   ├── store.py                    # TaskStore（原子受理/领取/发布/控制意图）
│   └── discovery.py                # [Phase 2 契约预留] DiscoverySource
├── core/                           # L2: 应用编排与边界 DTO
│   ├── dto.py                      # Pydantic v2 单源 DTO（供 MCP v2 与 CLI 共享）
│   ├── client.py                   # KilidownClient（所有入口唯一调用面）
│   ├── orchestrator.py             # 两步受理、后台解析、活动合并与差量补缺
│   ├── worker.py                   # 单实例调度 Worker、LockFileEx、lease_epoch 续租
│   ├── spawner.py                  # Windows 启动与宿主 Job Object 限制检测
│   ├── publisher.py                # staged -> validated -> publishing -> committed 与重启对账
│   ├── path_guard.py               # root_id 白名单、重解析点/软链/保留名/UTF-16 长度预算
│   ├── template.py                 # 白名单变量模板渲染（禁属性遍历与表达式）
│   ├── rate_limit.py               # 预算扣减、首次 412/-352 共享冷却、唯一 probe_owner
│   ├── redaction.py                # 白名单日志与引擎管道实时脱敏
│   └── events.py                   # 进程内观察者 EventBus
├── adapters/                       # L4: 可插拔实现
│   ├── downloaders/
│   │   ├── yutto.py                # yutto 2.3.1（TOML 私有认证、muxed_media、非 TTY 适配）
│   │   ├── yt_dlp.py               # yt-dlp 2026.12.12（Netscape 私有副本、受限字段输出）
│   │   └── bbdown_next.py          # [Phase 1 预留]
│   ├── bilibili/
│   │   ├── http_client.py          # 按账号/站点/策略隔离会话 + trust_env=False 保持 TLS 校验
│   │   ├── wbi.py                  # 请求客户端签名与持久化 TTL 缓存（含负缓存与刷新互斥）
│   │   ├── url_parser.py           # 规范 BV/AV/单 P/HTTPS 短链逐跳校验（禁私网/回环）
│   │   └── resolver.py             # MetadataResolver 实现
│   ├── auth/
│   │   ├── vault.py                # DPAPI 当前用户范围加密私有文件 + 受保护 DACL 临时载体
│   │   └── qr_login.py             # 本地扫码登录状态机与票据销毁（无 CDP 导入）
│   ├── postprocess/
│   │   ├── media_probe.py          # ffprobe 轨道/容器/时长核验与磁盘峰值预留
│   │   ├── ffmpeg_mux.py           # 仅 raw_tracks 单次混流（P0.5 承担主动转码）
│   │   ├── subtitle.py             # SRT 规范化与纯文本/分段转录派生视图
│   │   ├── danmaku.py              # P0 XML 规范化（P0.5 ASS 转换）
│   │   ├── cover.py                # P0 原样封面魔数校验（P0.5 jpg/webp 转换）
│   │   └── metadata_nfo.py         # 白名单 JSON + XML 1.0 控制字符过滤单视频 NFO
│   ├── storage/
│   │   ├── sqlite_runtime.py       # 解释器 SQLite 版本/源码标识门禁（拦 3.50.4 & 3.51.0-3.51.2）
│   │   ├── sqlite_store.py         # autocommit=True 显式短事务 + FULL/NORMAL 分级 + BUSY 退避
│   │   └── migrations/             # 独占版本化 Schema 迁移（P0 不建 Phase 2 表）
│   └── discovery/                  # [Phase 2 实施] bili_api / scrapling_sub / rss / json_drop
├── bootstrap/
│   └── container.py                # Composition Root
└── entrypoints/                    # L5: 入口薄壳
    ├── cli/                        # Typer CLI（统一 --json 信封 / --jsonl 快照）
    ├── mcp/                        # 官方 mcp v2 MCPServer stdio 传输
    └── http/                       # [V3 预留]
```

---

## 2. 六大核心 Port 契约与下载引擎能力声明

| Port 接口 | 核心职责 | 强解耦与安全边界 |
| --- | --- | --- |
| **`DownloaderAdapter`** | `capabilities()`、`check_health()`、`execute(req, on_progress, cancel_event)` | 返回类型化 `DownloadResult`（相对路径、轨道身份、实际参数、混流归属、`resume_status: resumed\|restarted\|reused_complete`、警告与明确失败类别）；严禁解析彩色日志或以退出码 0 推导成功 |
| **`MetadataResolver`** | `normalize_input()`、`resolve_media()`、`probe_formats()`、`fetch_subtitles()`、`fetch_danmaku()` | 内置 `BiliHttpClient` 与 WBI 签名缓存组件；应用级默认 `direct`（`trust_env=False` 并保留 TLS 验证）；Phase 1 承担集合分页展开 |
| **`AuthProvider`** | `get_status()`、`get_credentials()`、`begin_qr_login()`、`poll_qr_login()`、`logout()` | 固定 **DPAPI 当前用户范围加密私有文件**；不含 WBI 职责、不含 CDP 导入；注销采用脱敏墓碑与代数递增防旧令牌回写 |
| **`AssetPostProcessor`** | `order`、`required`、`supports(ctx)`、`process(ctx, cancel_event)` | 分级处理必需媒体校验与可选侧车；产出 `requested/produced/unavailable/failed/warnings`；可选项失败不回滚主片 |
| **`TaskStore`** | 两步受理、条件领取（`lease_epoch++`）、控制意图、发布清单提交与对账、共享风控预算 | 封装 SQLite WAL 串行短写事务与 BUSY 退避；所有网络/子进程/等待移出事务 |
| **`DiscoverySource`** | `[Phase 2]` `capabilities()`、`discover(cursor, limit)`、`health_check()` | 仅产观察候选与游标，不解析 `playurl`、不碰媒体目录 |

### 2.1 下载端口能力声明（如实对齐实测事实）

适配器通过 `EngineCapabilities` 显式声明自身能力，严禁应用层臆测：
- **`output_mode`**：`raw_tracks`（裸轨） | `muxed_media`（引擎自带混流） | `assets_only`（纯资产）
- **`credential_format`**：`yutto_toml` | `netscape_cookies` | `none`
- **`supports_non_tty_progress`**：bool（允许未知总量与阶段事件）
- **`supports_resume`**：bool + `resume_scope`（必须绑定引擎兼容版本与流身份）
- **`rate_limit_visibility`**：`process_boundary_only`（黑盒外部引擎只能限并发/重试/启动间隔与可观察错误，**不宣称逐请求全局限速**）
- **`supported_assets`**：显式枚举可原生拉取的资产类型

| 维度 | `yutto 2.3.1`（P0 主引擎） | `yt-dlp 2026.12.12`（P0 备用引擎） |
| --- | --- | --- |
| **产物与混流归属** | 常规音视频走自带 `MediaMuxer` + FFmpeg 混流（`muxed_media`），需同时传 `--dir` 与 `--tmp-dir` | 默认视频+音频内部合并（`muxed_media`；`--keep-video` 不等于禁混流） |
| **凭据格式（严格独立）** | `--auth-file` 读 UTF-8 **TOML**（`profiles.<name>` 含 `sessdata` 与可选 `bili_jct`）；禁用弃用 `--sessdata` 与内联 `--auth` | `--cookies FILE` 读写 **Netscape Cookie jar**（独立副本，保留域/路径/安全/过期时间；禁止共享或传 TOML） |
| **代理与配置隔离** | 默认 `proxy=auto`，须显式 `--proxy no` 停用系统代理；禁搜全局配置；默认 worker 8 须受控约束 | 显式传达空代理并验证生效；禁用户配置、非预期插件与缓存；传规范单视频地址与受限提取器 |
| **进度与退出判定** | stdout 非 TTY 时默认关闭进度条，降级为阶段事件 + 字节采样；区分 `ALREADY_EXISTS` 与 `NO_MEDIA_STREAM`（不能全算成功） | `--newline --progress-template` 与受限 `--print after_move:...`（仅打印白名单字段防整份 info 泄漏） |
| **断点与续传校验** | 暂存 `*_video.m4s` / `*_audio.m4s`；底层 Rust `ResumeFromLength` 依赖调用方确认资源身份（仅长度相同不足证同源） | 分段含 `.ytdl` 与片段，HTTP 依赖 `Content-Range`，不符可重下；**绝不与 yutto 互认检查点** |
| **资产差异** | `--save-cover`、SRT 字幕、单次 `--danmaku-format` 选 xml/ass/protobuf（P0 选 xml） | 弹幕为 `danmaku` 的 XML 字幕轨（不能当自然语言字幕），普通字幕转 SRT，显式跳过媒体 |

### 2.2 每项严格单混流者与资产责任链
1. **每项严格单混流者**：若适配器输出 `raw_tracks`，由 Kilidown 调一次 FFmpeg 混流并注入元数据；若输出 `muxed_media`，直接用 `ffprobe` 探测校验并归档（元数据能在该次生成注入则注入，否则以侧车 `metadata.json`/NFO 承载并标注能力差异），**严禁静默二次全量 remux**。
2. **固定资产责任链**：引擎返回经校验的原始资产清单 → 若缺失或需派生，由 `MetadataResolver` 拉取规范原始数据 → `AssetPostProcessor` 消费规范输入。`assets_only` 模式必须验证无视频/音频字节传输。
3. **断点绑定与隔离**：断点目录绑定 `item_id + engine_id + engine_version + bvid + cid + stream_id + codec + expected_len + validator`。遇切引擎、换画质、身份不足、`Content-Range` 不符或远端变化，隔离旧片并安全重下，明确记录 `resumed` / `restarted` / `reused_complete`。

---

## 3. 两步受理模型、Worker 生命周期与 Windows 进程边界

### 3.1 两步受理模型（离线毫秒回执，网络永不进写事务）

```mermaid
sequenceDiagram
    actor Caller as AI (MCP) / CLI
    participant Entry as L5/L2 入口进程
    participant DB as SQLite WAL (已修补运行库)
    participant Spawner as WorkerSpawner (短互斥 + Job 检测)
    participant Worker as 单实例后台 Worker
    participant Engine as DownloaderAdapter + Publisher

    Caller->>Entry: download_media / submit_batch_download (1..10 独立输入)
    Entry->>Entry: 离线校验：输入形态/数量上限/root_id 授权/参数合法性
    Entry->>DB: BEGIN IMMEDIATE (FULL 写)：写 jobs + job_inputs + 幂等键
    DB-->>Entry: COMMIT 成功（无任何网络 I/O）
    Entry->>Spawner: ensure_worker_running()（生命周期短互斥内检锁/启候选）
    Spawner-->>Entry: worker_state (warming|ready|failed) + background_guarantee
    Entry-->>Caller: 立即回执 { job_id, status, accepted_inputs, resolution_complete:false, poll_after_sec }

    Note over Worker,Engine: 独立进程后台执行（若宿主允许脱离）
    loop 队列存在可执行工作（含解析意图 / 下载分项 / 对账发布）
        Worker->>DB: 短事务 claim（校验控制状态/冷却/租约，lease_epoch++）
        Worker->>Worker: 后台联网解析 job_inputs -> 写入 job_items（幂等合并活动工作）
        Worker->>Engine: 获取最新直链 -> 下载至独占暂存区（每 30s 独立续租）
        Worker->>DB: staged -> validated -> publishing 写入持久发布清单
        Worker->>Engine: 防覆盖落盘发布（校验路径/重解析点/魔数/ffprobe）
        Worker->>DB: 短事务 committed 登记资产并收尾 -> 回收暂存
    end
    Note over Worker: 短互斥内复核无可执行工作且真正空闲满 30s -> 注销释放 LockFileEx 退出
```

- **离线受理回执**：未知计数一律为 `null`；`resolution_complete: false` 明确标识尚未完成后台联网解析。解析失败的输入保留在 `job_inputs` 中可查询、计数与重试，绝不凭空消失。
- **幂等重放与短等预算**：重复相同 `caller_scope + idempotency_key + canonical_request_hash` 返回原 `job_id`；同键配不同请求返回 `ERR_VALIDATION_FAILED`（冲突）。MCP 默认立即回执或显式 `wait_timeout_sec`（`0..30s`）**从请求入口算总预算**（含锁等待，预留协议返回余量），到期按真实状态返回并附 `wait_expired: true`。
- **`dry_run` 语义**：只做预演与估算，不建下载任务、不拉媒体、不建目录（若触发远端预检则计入风控访问预算）。

### 3.2 Windows 单实例锁、进程启动与退出交接铁律

1. **禁止混用创建标志**：Microsoft 文档明确 `DETACHED_PROCESS` 与 `CREATE_NO_WINDOW` 同时使用会导致后者被忽略。启动固定解释器绝对路径、明确工作目录、最小环境、`stdin` 接空设备、关闭无关可继承句柄，stdout/stderr 走受控脱敏管道。
2. **诚实回报 `background_guarantee`**：检测宿主 Job Object 限制，如实返回 `verified_detached` / `best_effort` / `host_bound`。受限宿主尊重限制，不承诺所有宿主关窗必存活；如需强制关窗后台继续，仅提供用户显式启用、同账号无提权的按需计划任务入口。
3. **不可继承 `LockFileEx` 独占字节锁**：单例作用域绑定规范化账本路径与当前用户 SID（`--db` 与 `KILIDOWN_HOME` 解析必须一致）。锁文件常驻，Worker 持有不可继承的 `LockFileEx` 独占字节锁直至退出。**严禁依据 PID 删除锁或终止进程**；PID、创建时间、随机 `owner` 与心跳仅用于诊断。不同账本共用同一媒体根须另设目标占用规则或禁止该配置。
4. **生命周期短互斥防竞态**：提交方与退出方使用同一短时生命周期互斥。旧 Worker 在互斥区内重读可执行工作与唤醒代数，仍为空才注销并释放运行锁；提交方在互斥外等待候选实例发回带 `owner` 的 `ready` 回执（**严禁在持互斥时等待子进程 ready**），超时重查并区分 `warming`/`ready`/`failed`。
5. **`lease_epoch` 与子进程树管理**：`claim` 在短事务内校验状态、重试时间、预算与租约并递增 `lease_epoch`。120s 租约每 30s **独立线程/协程续租**（不依赖引擎报进度），所有续租、进度、发布与结束写回均校验 `owner + lease_epoch + status`，失配立即停止。引擎与 FFmpeg 进程树由 Worker 托管，旧树确认清理或隔离后才允许接管暂存。
6. **30s 空闲退出与到期唤醒责任**：空闲计时从**真正无可执行工作**开始；暂停（`paused`）的 job 不保活。对未来 `next_retry_at`、租约过期与熔断到期，必须明确唯一唤醒者：有自动重试承诺且无外部唤醒配置时低耗等待至到期（或经已配置外部唤醒再退出）；若无唤醒保障则标记 `needs_resume` 由下次显式恢复处理。

---

## 4. 规范身份、三类键、路径安全与可恢复发布

### 4.1 规范身份与三类键分离（根除 BV 大写改写与误合并）

- **BVID/AV 身份规范化**：**仅统一 `BV` / `AV` 前缀为大写，严格保留编码载荷原大小写**（如 `bv1xx411c7mD` → `BV1xx411c7mD`；严禁改成 `BV1XX411C7MD`）。AV、短链、指定单 P 均以接口返回的规范 `bvid + cid` 确认身份。SQLite 身份比较强制区分大小写（`COLLATE BINARY`），Windows 文件碰撞另作不区分大小写检查。
- **三类键严格分离**：
  1. **请求幂等键**：`(caller_scope, idempotency_key, canonical_request_hash)` —— 决定重放是否返回同一 `job_id`；
  2. **活动工作键（`active_work_key`）**：`media_key(bvid:cid) + target_policy_key(root_id:subdir_policy) + mode + expanded_media_spec_hash` —— 通过 **SQLite 条件唯一索引**约束占用工作权的活动状态（`queued/resolving/running/retry_wait/publishing`）；跨 job 合并通过 `job_item_links` 保留从项引用与各自额外资产需求，**取消从项绝不杀掉主项共享下载**；主项终止时重新核对从项缺集。
  3. **已归档资产键**：按 `(bvid, cid, resolved_video_codec, resolved_audio_codec, container, root_id, relative_dir, kind, format, lang, track_id)` 检索；**请求画质与实际降级结果分列存储**（低档命中高档请求须显式允许）。`abs_path` 仅用于物理碰撞检查，不再充当内容身份键。

### 4.2 状态机分离：`desired_state` 与真实执行态

- **`jobs.desired_state`**：`run` | `pause` | `cancel`
- **`jobs.status`**：`queued` | `resolving` | `running` | `pausing` | `paused` | `cancel_requested` | `cancelled` | `needs_resume` | `completed` | `partial_failed` | `failed`
- **`job_items.status`**：`queued` | `running` | `retry_wait` | `pausing` | `paused` | `publishing` | `completed` | `skipped` | `failed` | `cancelled`
- **控制语义**：
  - `pause`：停止领取新分项，在途分项安全到达边界并显示 `pausing`（不杀在途健康写入）；
  - `cancel`：置 `cancel_requested`，待进程树确认停止且发布冲突处理完毕后再转 `cancelled`（**已提交成功不能被迟到取消回滚，已受理取消不能被旧进度覆盖**）；
  - `resume`：仅作用于暂停态；`retry_failed`：仅重排可重试失败项（记录新 attempt 并保留历史）；取消项需用户显式重提或新恢复指令；
  - `skipped`：正式分项状态统一为 `skipped`（命中原因记为 `skipped_existing`）；全部命中映射 `completed`；成功与失败并存映射 `partial_failed`。

### 4.3 授权根白名单、安全模板与路径防护

1. **授权根仅本机配置**：MCP **严禁自由传入 `output_root`**，仅接受 `root_id`（解析至本机可信配置授权根）与白名单相对模板；`--db` 仅允许受信任启动方配置；`--readonly` 禁写工具、禁唤醒 Worker、禁迁移与远程写。
2. **模板白名单**：仅解释 `{uploader}` / `{uploader_mid}` / `{collection}` / `{category}` / `{bvid}` / `{cid}` / `{pubdate}` / `{year}` / `{title}` / `{p_index}` / `{p_title}` / `{quality}` / `{codec}` 与有限日期格式，禁用属性遍历、索引与任意表达式。`quality`/`codec` 在最终 `ffprobe` 后渲染（预演标注暂估）。
3. **Windows 命名与重解析点校验**：
   - 替换 `< > : " / \ | ? *` 与控制字符 `0x00–0x1F`；拒绝绝对路径、盘符相对路径、UNC/设备命名空间（`\\?\`）、NTFS ADS 数据流（`:`）、段尾 `.` 或空格、带扩展名的保留设备名（`CON.txt` 等）；
   - 按 **UTF-16 单元**计算总路径长度预算（含根、临时后缀与多语言扩展名），截断时**保留稳定 `bvid`（含原大小写）与短冲突后缀**；
   - 限制同盘本地非同步 NTFS 媒体根；发布与读取前重新校验最终路径、父目录身份与 **reparse point / symlink / junction / 可疑硬链接**；默认**严禁静默覆盖未知文件**；按卷语义检查大小写碰撞。
4. **URL 安全边界**：仅接受规范 BV/AV 或允许的 HTTPS B 站视频/短链；短链解析限制跳数、超时与大小，逐跳核验域名、端口与解析 IP（**禁回环、私网及非预期协议**），跨主机绝不转发 Cookie；传给下载器的一律是重建后的规范单视频地址。
5. **不可信内容提示**：外部标题、简介、字幕、XML 与 JSON 均视为不可信数据，向模型返回转录内容时必须标注不可信边界，严禁自动执行其中的指令。

### 4.4 格式字段拆分与内置预设（P0 必含 4K）

拆分**输出容器（`container`）**、**目标音频编码（`audio_codec`）**与**处理策略（`audio_policy`: `copy` | `transcode`）**，明确 `quality` 为上限偏好并单独表达 `allow_downgrade`、`fps`、`dynamic_range`、`codec_preference`：

| 预设 ID | 阶段 | 模式 | 容器 / 音频策略 | P0 资产范围（P0.5 增量注记） |
| --- | :---: | --- | --- | --- |
| **`archive_4k`** | **P0（必过验收）** | `video` | `mkv`（优先）/`mp4`，`quality=4k`（2160p 上限，无源可按策略降级），`audio_policy=copy` | 原样封面 + SRT + XML 弹幕 + 白名单 `metadata.json` + 单视频 NFO（8K/HDR/杜比留 P1） |
| **`archive_1080p`**（默认） | **P0** | `video` | `mp4`，`quality=1080p`，`audio_policy=copy` | 原样封面 + SRT + 白名单 `metadata.json` + 单视频 NFO |
| **`ai_transcript`** | **P0** | `assets_only` | 无媒体流（校验零音视频字节传输） | SRT 字幕 + 按需派生纯文本/分段转录 + 原样封面 + 白名单 `metadata.json`（无字幕明确报错不冒充） |
| **`audio_podcast`** | **P0**（转码 **P0.5**） | `audio_only` | P0 直出原生 M4A/AAC 或原生无损（禁有损转 FLAC 标无损）；P0.5 增 `transcode` MP3/FLAC | 原样封面 + SRT + 白名单 `metadata.json` |

### 4.5 持久发布提交协议与每卷峰值空间预留

- **四阶段发布状态**：`staged → validated → publishing → committed`（写入 `job_items.publish_stage` 与 `publish_manifest_json`）。
  1. `staged`：写入独占临时区 `<root>/.kilidown-tmp/<item_id>/<commit_id>/`；
  2. `validated`：按类别执行真实校验——视频 `ffprobe` 校验轨道/容器/时长/可用性，字幕可解析，封面魔数签名与声明匹配，JSON/XML NFO 可重解析（`bytes > 0` 仅作快速提示）；
  3. `publishing`：短事务先持久化冻结发布意图（最终路径、提交 ID、归属、预期大小/摘要、必需与可选清单），再逐文件防覆盖发布（全新独占目录且同卷可整体重命名到不存在目标；补差至既有目录逐文件防覆盖并处理 Windows 短暂文件占用锁）；
  4. `committed`：最后一个短事务登记 `downloaded_assets`、标记完成并更新 job，随后回收暂存。
- **重启对账（Reconcile）**：仅核对带发布意图且未 `committed` 的项——同内容已就位则补登记，缺文件则从暂存补交，遇未知文件冲突则保留双方并报 `ERR_PUBLISH_CONFLICT`，**绝不先删除旧媒体**。注：账本提交保证“索引对读者一致”，不夸大宣称“外部扫描器永远看不到半套文件”。
- **每卷并发存活峰值空间预留**：按目标卷汇总 `并发在途工作 + 旧目标保留 + 已存分片 + 混流/转码副本 + 侧车元数据 + 安全余量`（例：10 GiB 最终文件在混流期峰值可超 20 GiB）；纯字幕不机械套 2 GB 下限；未知长度流持续监控水位并设上限。磁盘满时停止增长并保留已校验暂存与错误，不破坏已提交资产。

---

## 5. SQLite WAL 统一数据模型与运行库门禁

### 5.1 运行库与连接初始化硬门槛

1. **运行库校验**：逐一核验 CLI、MCP、Worker 解释器路径、架构、`sqlite3.sqlite_version` 与 `sqlite_source_id()`。**拦截 `3.50.4`、`3.51.0–3.51.2` 及其他已知未修补 WAL Reset 缺陷版本**，强制绑定 `>= 3.50.7` 且非 `3.51.0–3.51.2`（推荐 `>= 3.51.3`）。受影响运行库禁止启用多连接 WAL 写路径。
2. **目录与事务设置**：DB、`-wal`、`-shm` 必须位于同一本地非同步 NTFS 目录。首次建库与版本迁移互斥执行并读回 `journal_mode=wal`。每线程/操作独立管理连接，采用 **`autocommit=True` + 显式 SQL `BEGIN IMMEDIATE` / `COMMIT` / `ROLLBACK`**（避免隐式嵌套事务）；同步 SQLite 不得阻塞 MCP 异步事件循环。

```sql
-- 连接初始化（事务外）
PRAGMA foreign_keys = ON;
PRAGMA busy_timeout = 5000;   -- 须小于调用剩余预算，外层配合有界随机退避
PRAGMA synchronous = FULL;    -- 受理/控制/正式提交关键写连接使用 FULL；纯进度快照可按需放宽
PRAGMA temp_store = MEMORY;
```

### 5.2 P0 核心表 DDL（严格不提前建 Phase 2 监控表）

```sql
-- 1. 本地账号 Profile（零明文凭据；支持注销墓碑化）
CREATE TABLE auth_profiles (
    profile_id            TEXT PRIMARY KEY,
    display_label         TEXT NOT NULL,
    uid_masked            TEXT,
    username_masked       TEXT,
    vault_ref             TEXT,            -- DPAPI 当前用户加密私有文件引用（注销后置空）
    auth_source           TEXT NOT NULL,   -- qr|cookie_file(P0.5)
    refresh_capable       INTEGER NOT NULL DEFAULT 0,
    credential_generation INTEGER NOT NULL DEFAULT 1,
    vip_status            TEXT NOT NULL DEFAULT 'unknown', -- none|vip|unknown
    cookie_health         TEXT NOT NULL DEFAULT 'missing', -- valid|expiring_soon|expired|missing|revoked
    last_verified_at      TEXT,
    is_default            INTEGER NOT NULL DEFAULT 0,
    deleted_at            TEXT,            -- 注销墓碑时间，避免外键阻断历史任务
    created_at            TEXT NOT NULL,
    updated_at            TEXT NOT NULL
);
CREATE UNIQUE INDEX idx_auth_single_default ON auth_profiles(is_default) WHERE is_default = 1 AND deleted_at IS NULL;

-- 2. 格式预设（P0 内置不可变；P0.5 开放自定义编辑）
CREATE TABLE presets (
    preset_id        TEXT PRIMARY KEY,
    name             TEXT NOT NULL,
    description      TEXT,
    is_builtin       INTEGER NOT NULL DEFAULT 0,
    is_default       INTEGER NOT NULL DEFAULT 0,
    mode             TEXT NOT NULL,        -- video|audio_only|assets_only
    container        TEXT,                 -- mp4|mkv|m4a|mp3|flac
    quality          TEXT,                 -- 4k|1080p60|1080p|720p|480p|best|worst (8k 留 P1)
    allow_downgrade  INTEGER NOT NULL DEFAULT 1,
    codec_preference TEXT,                 -- auto|avc|hevc|av1
    audio_codec      TEXT,                 -- aac|flac|mp3|opus
    audio_policy     TEXT,                 -- copy|transcode(P0.5)
    engine_policy    TEXT NOT NULL DEFAULT 'auto', -- auto|yutto|yt_dlp
    assets_json      TEXT NOT NULL,
    naming_template  TEXT NOT NULL,
    updated_at       TEXT NOT NULL
);

-- 3. 任务主表（含请求幂等键与控制意图）
CREATE TABLE jobs (
    job_id              TEXT PRIMARY KEY,
    caller_scope        TEXT NOT NULL,     -- mcp|cli|scheduler
    idempotency_key     TEXT,
    request_hash        TEXT NOT NULL,     -- 规范化请求摘要
    label               TEXT,
    profile_id          TEXT REFERENCES auth_profiles(profile_id) ON DELETE SET NULL,
    preset_id           TEXT REFERENCES presets(preset_id),
    root_id             TEXT NOT NULL,     -- 本机授权根白名单 ID，禁任意路径
    spec_json           TEXT NOT NULL,     -- 冻结不可变有效配置快照
    desired_state       TEXT NOT NULL DEFAULT 'run', -- run|pause|cancel
    status              TEXT NOT NULL,     -- queued|resolving|running|pausing|paused|cancel_requested|cancelled|needs_resume|completed|partial_failed|failed
    resolution_complete INTEGER NOT NULL DEFAULT 0,
    accepted_inputs     INTEGER NOT NULL DEFAULT 0,
    concurrency         INTEGER NOT NULL DEFAULT 2,
    created_at          TEXT NOT NULL,
    started_at          TEXT,
    finished_at         TEXT,
    updated_at          TEXT NOT NULL
);
CREATE UNIQUE INDEX idx_jobs_idempotency ON jobs(caller_scope, idempotency_key) WHERE idempotency_key IS NOT NULL;

-- 4. 两步受理离线输入意图表（无须联网即可落库）
CREATE TABLE job_inputs (
    input_id            TEXT PRIMARY KEY,
    job_id              TEXT NOT NULL REFERENCES jobs(job_id) ON DELETE CASCADE,
    seq_no              INTEGER NOT NULL,
    sanitized_source    TEXT NOT NULL,     -- 脱敏规范输入引用（无签名直链/跟踪参数）
    input_kind          TEXT NOT NULL,     -- bvid|avid|url|short_url
    requested_part      INTEGER,           -- P0 仅支持显式单 P
    resolution_status   TEXT NOT NULL DEFAULT 'pending', -- pending|resolved|failed|skipped
    error_code          TEXT,
    error_message       TEXT,
    updated_at          TEXT NOT NULL,
    UNIQUE(job_id, seq_no)
);

-- 5. 任务分项表（解析完成后写入，粒=单视频单 P）
CREATE TABLE job_items (
    item_id               TEXT PRIMARY KEY,
    job_id                TEXT NOT NULL REFERENCES jobs(job_id) ON DELETE CASCADE,
    input_id              TEXT NOT NULL REFERENCES job_inputs(input_id),
    bvid                  TEXT NOT NULL COLLATE BINARY, -- 仅统一 BV 前缀，严保载荷原大小写！
    cid                   INTEGER NOT NULL,
    p_index               INTEGER NOT NULL DEFAULT 1,
    title                 TEXT NOT NULL,
    uploader              TEXT,
    uploader_mid          TEXT,
    collection            TEXT,
    pubdate               TEXT,
    duration_sec          INTEGER,
    active_work_key       TEXT NOT NULL,   -- 媒体身份+目标策略+模式+展开规格摘要
    requested_quality     TEXT,
    resolved_quality      TEXT,
    resolved_codec        TEXT,
    downgrade_reason      TEXT,
    mode                  TEXT NOT NULL,
    root_id               TEXT NOT NULL,
    relative_dir          TEXT NOT NULL,
    base_filename         TEXT NOT NULL,
    temp_dir              TEXT,
    engine_used           TEXT,
    resume_status         TEXT,            -- resumed|restarted|reused_complete
    desired_state         TEXT NOT NULL DEFAULT 'run',
    status                TEXT NOT NULL,   -- queued|running|retry_wait|pausing|paused|publishing|completed|skipped|failed|cancelled
    stage                 TEXT,
    publish_stage         TEXT,            -- staged|validated|publishing|committed
    publish_commit_id     TEXT,
    publish_manifest_json TEXT,
    progress_percent      REAL,            -- 未知总量存 NULL，禁止 NaN/Inf
    downloaded_bytes      INTEGER NOT NULL DEFAULT 0,
    total_bytes           INTEGER,
    attempt_count         INTEGER NOT NULL DEFAULT 0,
    max_attempts          INTEGER NOT NULL DEFAULT 3,
    next_retry_at         TEXT,
    lease_owner           TEXT,
    lease_epoch           INTEGER NOT NULL DEFAULT 0,
    lease_expires_at      TEXT,
    error_code            TEXT,
    error_reason          TEXT,
    error_message         TEXT,
    created_at            TEXT NOT NULL,
    updated_at            TEXT NOT NULL
);
-- 活动工作条件唯一索引：根除并发重复下载
CREATE UNIQUE INDEX idx_job_items_active_unique
ON job_items(active_work_key)
WHERE status IN ('queued', 'running', 'retry_wait', 'pausing', 'paused', 'publishing');
CREATE INDEX idx_job_items_claim ON job_items(status, next_retry_at, lease_expires_at);
CREATE INDEX idx_job_items_job ON job_items(job_id, status);

-- 6. 跨 job 活动合并从项关联表（取消从项不杀共享下载）
CREATE TABLE job_item_links (
    link_id             TEXT PRIMARY KEY,
    subscriber_job_id   TEXT NOT NULL REFERENCES jobs(job_id) ON DELETE CASCADE,
    primary_item_id     TEXT NOT NULL REFERENCES job_items(item_id) ON DELETE CASCADE,
    extra_assets_json   TEXT,
    link_status         TEXT NOT NULL DEFAULT 'active', -- active|cancelled|fulfilled
    created_at          TEXT NOT NULL,
    UNIQUE(subscriber_job_id, primary_item_id)
);

-- 7. 已归档资产表（本地媒体库事实源；逻辑键与物理路径分离）
CREATE TABLE downloaded_assets (
    asset_id            TEXT PRIMARY KEY,
    archive_id          TEXT NOT NULL,     -- 归档组 ID（关联一次单视频单 P 归档快照）
    bvid                TEXT NOT NULL COLLATE BINARY,
    cid                 INTEGER NOT NULL,
    p_index             INTEGER NOT NULL DEFAULT 1,
    title               TEXT NOT NULL,
    uploader            TEXT,
    uploader_mid        TEXT,
    collection          TEXT,
    pubdate             TEXT,
    root_id             TEXT NOT NULL,
    relative_dir        TEXT NOT NULL,
    relative_path       TEXT,              -- 不可用资产为空
    kind                TEXT NOT NULL,     -- video|audio|cover|subtitle|danmaku|metadata_json|nfo
    format              TEXT NOT NULL,     -- mp4|mkv|m4a|flac|mp3|jpg|webp|srt|ass|xml|json|nfo
    lang                TEXT NOT NULL DEFAULT '',
    track_id            TEXT NOT NULL DEFAULT '',
    required            INTEGER NOT NULL DEFAULT 0,
    availability_status TEXT NOT NULL DEFAULT 'produced', -- produced|unavailable|failed|missing|corrupted
    unavailable_reason  TEXT,
    recheck_after       TEXT,
    bytes               INTEGER,
    sha256              TEXT,
    requested_quality   TEXT,
    resolved_quality    TEXT,
    resolved_codec      TEXT,
    resolved_audio      TEXT,
    container           TEXT,
    job_item_id         TEXT REFERENCES job_items(item_id) ON DELETE SET NULL,
    downloaded_at       TEXT NOT NULL
);
CREATE UNIQUE INDEX idx_assets_logical
ON downloaded_assets(bvid, cid, root_id, relative_dir, kind, format, lang, track_id);
CREATE INDEX idx_assets_archive ON downloaded_assets(archive_id);
CREATE INDEX idx_assets_bvid ON downloaded_assets(bvid, cid);

-- 8. 跨进程共享风控冷却与限流预算表（含半开探针所有权）
CREATE TABLE rate_limit_state (
    scope            TEXT PRIMARY KEY,     -- bilibili:global | bilibili:account:<id> | endpoint:<group>
    state            TEXT NOT NULL,        -- normal|throttled|circuit_open|half_open
    consecutive_hits INTEGER NOT NULL DEFAULT 0,
    tokens           REAL,
    last_refill_at   TEXT,                 -- UTC ISO-8601，防御时钟回拨与超量补充
    cooldown_until   TEXT,
    probe_owner      TEXT,                 -- 半开探测唯一持有者
    probe_until      TEXT,                 -- 崩溃后可到期重领
    last_error_code  TEXT,
    updated_at       TEXT NOT NULL
);
```

> **Phase 2 迁移预留**：`discovery_sources` 与 `seen_items`（联合唯一 `(source_id, platform, item_id, event_version)`）不在 P0 创建，将在 Phase 2 通过独占 Schema 迁移脚本加入，详见 [05-monitoring-and-scrapling-comparison.md](05-monitoring-and-scrapling-comparison.md)。升级前自动备份数据库，旧 Worker 与新入口混跑须按 `schema_version` 安全拒绝。

---

## 6. 凭据安全、DACL 隔离与统一风控防线

### 6.1 废除无效 `chmod 0600`，落地 Windows DPAPI + 受保护 DACL

1. **固定唯一持久加密后端**：**Windows DPAPI 当前用户范围（`CryptProtectData` / `CryptUnprotectData`）加密本地私有文件**。禁止机器范围加密、禁止出错后回退明文。*边界说明：相同用户权限下的恶意程序不在 DPAPI 隔离范围内。*
2. **临时注入载体**：引擎 CLI 仅能读文件时，在用户本地非同步目录、创建时即具**受保护 Windows DACL** 的私有父目录内（关闭宽泛继承、核对有效权限、仅授权当前用户 SID 与必需系统主体、拒绝重解析点），为每次执行独占创建随机文件。旁文件（如 yt-dlp 回写 jar 旁文件）同权；**刷新令牌永不交给下载器**；禁用明文命令行传参，环境变量不作默认替代。进程树退出后清理，启动仅清扫能证明无活动 owner 的残留。明示临时明文存在期，不承诺安全擦除。
3. **管道级脱敏**：引擎输出直接写盘会绕过 Python 正则过滤器。必须经受控管道读取并以字段白名单记录日志/异常/Pydantic 回显/命令快照/二维码 URL/带签名查询直链，敏感值统一替换 `***REDACTED***`。禁用 debug 转储、共享 Cookie jar 与异账号回写。

### 6.2 统一风控熔断口径（全局一致）

| 场景 | 统一规则 |
| --- | --- |
| **首次 `412` / 业务码 `-352`** | **立即写入 `bilibili:global` 共享冷却（`circuit_open`）**；暂停 B 站新解析、新领取、**禁止自动换引擎或备用源绕过**；纯本地查询、取消、离线后处理不受阻 |
| **连续 3 次命中** | **延长冷却退避时长**（`30s → 60s → 120s → 300s → 900s` + 15% 随机抖动），绝不作为“放行前 2 次继续打”的许可 |
| **半开恢复（`half_open`）** | 到期后通过短事务条件更新抢占**唯一 `probe_owner` + `probe_until`**；同时只允许发 1 个合规探针；持有者崩溃可到期重领，成功清计数，失败再退避 |
| **账号失效（`-101`）** | 仅挂起相关账号需认证的工作，提示重新扫码，不误触发无认证请求冷却 |
| **WBI 签名失败** | 独立分类 `ERR_WBI_SIGN_FAILED`，检查时钟漂移（> 30s 告警）与最多 1 次受控刷新，不与 `412`/`-352` 混淆 |
| **预算扣减与原子性** | 同一短事务检查所有约束该请求的预算并取最晚到期时间，一次性扣减，拿不到全部释放，**等待不占 SQLite 写锁或全部执行槽** |
| **自有 HTTP vs 黑盒引擎限流** | 自有 HTTP（`BiliHttpClient`）执行**逐请求令牌桶限流**（默认 API 1.5 req/s、burst 3、抖动 400–1200ms）；外部引擎（`yutto` / `yt-dlp`）如实声明**仅能做进程边界限流**（并发 1–2、内部重试约束、启动间隔与可观察错误），不宣称能感知黑盒内部每次 412 |
| **WBI 缓存与代理** | 单进程会话按账号/站点/策略隔离，`trust_env=False` 仍保留 TLS 验证；WBI 缓存明确存储位置、版本、TTL（12h）、刷新互斥与失败短负缓存；不宣称无实测的降风控百分比 |
