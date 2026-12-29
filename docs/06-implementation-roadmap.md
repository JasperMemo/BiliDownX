# Kilidown 分阶段可执行施工路线图、放行门禁与回归清单

> **文档角色**：工程实施手册、放行门禁（G0–G4）、最小反例回归矩阵（T01–T12）与防回归 Checklist  
> **执行基线（2026-12-29）**：  
> - **彻底移除浏览器 CDP 一键导入**（P0 与 P0.5 均不做）；  
> - **P0 最小铁桶闭环必须支持 4K（2160p）视频下载**（`archive_4k` 为 P0 必过验收项）；  
> - **两步交付**：先完成 **P0（最小铁桶闭环）** 并通过门禁，再施工 **P0.5（增强增量）**；大规模结构化批量归 **Phase 1**，自动监控归 **Phase 2**，回环 HTTP/Web/AI 后处理归 **V3**。

---

## 0. 施工前环境初始化与硬门槛（Windows 本机）

工作区：`D:\Orca workspace\Kilidown\sandtiger`（分支 `JudgeZhao/refactor-bilidown`）。

1. **项目初始化（注意 `uv init` 参数位置）**：
   ```powershell
   uv init --package --name kilidown --python 3.13 .
   ```
   - **P0 核心依赖**：`pydantic>=2.12`、`mcp`（**锁定已验证的 v2 小版本**，确认可导入 `from mcp.server.mcpserver import MCPServer, Context`）、`typer`、`curl-cffi`、`httpx`。
   - **延迟引入**：`pyyaml` 留待 **Phase 1** 支持本地 Manifest 时加入。
   - **开发依赖**：`pytest`、`pytest-asyncio`、`ruff`、`mypy`。
   - **SQLite 运行库硬门槛（阻断级）**：**必须逐一核验 CLI、MCP、Worker 实际解释器的 `sqlite3.sqlite_version` 与 `sqlite_source_id()`**。本机默认 Python 3.13.14 载入的 `SQLite 3.50.4` 及 `3.51.0–3.51.2` 均受官方 WAL Reset 竞态缺陷影响，**必须拦截并改绑已修补的隔离运行库（`>= 3.50.7` 且排除 `3.51.0–3.51.2`，推荐 `>= 3.51.3` 或经验证的官方回补构建）**；禁止手工替换系统 DLL。
2. **外部下载工具隔离安装（注意 `uv.lock` 不锁 `uv tool` 环境）**：
   - `uv tool install yutto==2.3.1`（记录绝对路径与校验值；注：Windows wheel 含 Rust 原生扩展 `_core.pyd` 及 `biliass==2.5.0`，并非纯 Python，需检查目标架构 wheel 与导入）；
   - `uv tool install yt-dlp==2026.12.12`（记录绝对路径与校验值；保留上一已通过版本）；
   - 核验本机 `C:\ffmpeg\bin\ffmpeg.exe` 与 `ffprobe.exe`（不仅凭版本号推定编解码能力，实际流须验证）；
   - 启动时**不依赖宿主 PATH 或当前工作目录，不自动联网更新工具**。
3. **默认本地目录（非同步 NTFS，支持 `KILIDOWN_HOME` 重定向）**：
   - `%USERPROFILE%\.kilidown\kilidown.db`（禁放 NAS/SMB/云同步盘）；
   - `%USERPROFILE%\.kilidown\logs\`（白名单脱敏管道日志）；
   - `%USERPROFILE%\.kilidown\worker.lock`（常驻文件，使用不可继承 `LockFileEx` 独占字节锁）；
   - `%LOCALAPPDATA%\Kilidown\vault\`（受保护 DACL 私有目录，存放 DPAPI 当前用户范围加密凭据与短暂独占随机注入文件）；
   - `<authorized_root>\.kilidown-tmp\<item_id>\<commit_id>\`（独占暂存隔离区）。

---

## 1. 分阶段施工任务卡

### Phase 0（P0）：最小铁桶闭环（当前最高优先级）

**目标**：交付安全、身份一致、4K 可达、故障可恢复的最小完整闭环。**禁止提前创建 Phase 2 监控表（`discovery_sources`/`seen_items`），禁止提前实现 Phase 1 大规模集合展开。**

| 模块 | 核心文件 | 关键实现要点 |
| --- | --- | --- |
| **L1 Domain** | `domain/{models,identity,specs,states,errors}.py` | **零第三方依赖**；仅统一 `BV`/`AV` 前缀保留原大小写载荷；拆分容器/音频编码/策略；`desired_state` 与执行态分离；完整错误码与退出码映射 |
| **L3 Ports** | `ports/{downloader,resolver,auth,postprocess,store}.py` | 纯 `Protocol`；下载端口含 `EngineCapabilities`（`raw_tracks`/`muxed_media`/`assets_only`）；`discovery.py` 仅占位留 P2 |
| **SQLite WAL Store** | `adapters/storage/{sqlite_runtime,sqlite_store}.py` + `migrations/` | 拦截 SQLite `3.50.4`/`3.51.0–3.51.2`；`autocommit=True` + 显式 `BEGIN IMMEDIATE`；关键写 `FULL`；8 张 P0 核心表（含 `job_inputs`、`active_work_key` 条件唯一索引、`job_item_links`、`lease_epoch`、`publish_manifest_json`、`probe_owner`）；升级前自动备份 |
| **B 站薄解析与风控** | `adapters/bilibili/{http_client,wbi,url_parser,resolver}.py` + `core/rate_limit.py` | 按账号/站点隔离会话、`trust_env=False` 保留 TLS 校验；WBI 持久化 TTL/负缓存/刷新互斥；短链逐跳域/IP 校验禁私网回环；首次 `412`/`-352` 即写共享冷却，3 次延长冷却，唯一 `probe_owner` 半开探测 |
| **凭据与安全** | `adapters/auth/{vault,qr_login}.py` + `core/{path_guard,redaction}.py` | 仅扫码登录（**无 CDP**）；DPAPI 当前用户范围加密私有文件 + 注销墓碑化；受保护 Windows DACL 私有父目录创建独占临时文件（废除 `chmod 0600`）；管道脱敏；`root_id` 白名单 + 重解析点/软链/UTF-16 长度校验 |
| **可插拔引擎适配** | `adapters/downloaders/{yutto,yt_dlp}.py` | `yutto 2.3.1`（TOML 凭据、`--dir`/`--tmp-dir`、`--proxy no`、非 TTY 适配）；`yt-dlp 2026.12.12`（独立 Netscape jar、空代理、禁全局配置、受限 `--print`）；每项单混流者；断点绑定与隔离；明示进程边界限流 |
| **P0 资产与发布** | `core/{template,publisher}.py` + `adapters/postprocess/*` | 内置 4 套预设（**必过 `archive_4k` 4K**、`archive_1080p`、`ai_transcript`、`audio_podcast` 原生音频）；XML 弹幕、SRT 字幕、纯文本转录派生、原样封面魔数校验、白名单 JSON、过滤 XML 1.0 控制字符单视频 NFO；`staged→validated→publishing→committed` + `ffprobe` + 每卷并发峰值空间预留 |
| **Worker 与入口** | `core/{dto,client,orchestrator,spawner,worker}.py` + `entrypoints/{cli,mcp}/*` | 两步受理（离线落 `job_inputs`）；不混用 `DETACHED_PROCESS`/`CREATE_NO_WINDOW`，诚实回报 `background_guarantee`；`LockFileEx` + 生命周期短互斥 + 30s 空闲退出/唤醒责任；官方 `mcp` v2 `MCPServer`（8 Tools / 5 Resources / 2 Prompts，`get_job_status` 支持找回失联任务）+ CLI `--json`/`--jsonl` |

---

### Phase 0.5（P0.5）：增强增量（P0 通过全部门禁后开启）

- ASS 复杂弹幕与双格式弹幕（`xml+ass`）；
- MP3 / FLAC 主动转码（严禁把有损转 FLAC 标称为无损）；
- 多格式封面转换（`jpg`/`webp` 互转）；
- 自定义预设完整编辑、复杂模板格式化、高级多轨选择参数；
- 跨模板共用侧车、重命名整理、跨归档复用；
- 大规模 `library verify` 增量完整性巡检优化与精细 CDN 字节级预算评估；
- 可选额外本地 Cookie 文件受限导入（**仍不做 CDP 导入**）与自动刷新令牌维护策略增强。

> **口径纪律**：未完成的 P0.5 能力在 P0 阶段必须由核心服务返回 `ERR_CAPABILITY_UNSUPPORTED`，不得宣称已完成。

---

### Phase 1：大规模结构化批量与高阶画质（延后一期）
- 开放多 P 课程、合集/系列、收藏夹、UP 主投稿、稍后再看分页展开（`MetadataResolver`）；
- 支持 `parts` / `since_pubdate` / `keyword_filter`、本地 CLI 受限 Manifest（`500` 输入/`1,000` 展开项上限）与 `batch validate`（此时再引入 `PyYAML` 安全加载）；
- 冻结 tag/哈希并实测接入 `BBDownNext`（验证通过后才开放 8K / HDR / 杜比标签）；
- 新增 `batch_course_download` Prompt。

### Phase 2：自动更新监控闭环（延后二期）
- 通过独占迁移新增 `discovery_sources` 与 `seen_items`（联合唯一 `(source_id, platform, item_id, event_version)`）；
- 按 **2a 原生 `BiliApiSource` → 2b 可选 `ScraplingSubprocessSource` → 2c `RssSource` & `JsonDropSource`（读取 `D:\scrapling\weibo\data\posts.json`）** 分步落地；
- 新增 `sync_subscriptions` Tool、`subs` CLI、`sync_subscriptions_digest` Prompt 及同账号无提权 Windows 定时任务指引。

### Phase V3：远期生态扩展
- 按需挂载 `127.0.0.1` FastAPI + OpenAPI + 轻量 Web 台 + Streamable HTTP MCP + Whisper/Obsidian 后处理插件（局域网/远程暴露须另行安全评审）。

---

## 2. G0–G4 放行门禁

| 门禁 | 责任对象 | 必须提交的验证证据 | 不通过时 |
| --- | --- | --- | --- |
| **G0 版本和阶段** | 00 / 02 / 04 / 06 | 阶段注册清单快照、依赖锁、**CLI/MCP/Worker 实际 SQLite `sqlite_source_id()`**、`mcp` v2 导入与握手、两个引擎能力声明表 | 暂停依赖错误版本或未验证能力的施工 |
| **G1 契约和存储** | 03 / 04 | 未解析 `job_inputs` 离线落库、幂等重放唯一、活动合并从项取消不杀主项、`desired_state` 与真实状态分离、SDK 返回匹配 Schema、迁移脚本可回滚验证 | 不冻结 v1 数据库与对外接口 |
| **G2 平台和安全** | 02 / 03 / 06 | 正常/受限宿主 Job 矩阵、`LockFileEx` 并发十入口、30s 空闲边界、旧 `lease_epoch` 迟到拦截、DPAPI 与受保护 DACL 权限核验、重解析点/越权根拒绝、强杀残留清扫 | 禁用不安全目标与不可信凭据通道，不虚报关窗必存活 |
| **G3 端到端归档** | 00 原型 A/B / 03 / 04 | 公开或有权使用样本：**4K（`archive_4k`）`ffprobe` 校验**、1080P、仅字幕、纯音频原生、5–10 条独立链接、资产清单（`requested/produced/unavailable/failed/warnings`）、重复/补缺零视频字节、断点续传与发布恢复 | 未通过组合标注不可用，不静默降级为成功 |
| **G4 上游与恢复** | 03 / 04 / 06 | 本地模拟 `412`、`-352`、`-101`、超时、无 `Content-Length`、过期 URL、无范围续传、半开探针并发与崩溃、时间回拨、SQLite 长读争用与掉电模拟分级验证 | 关闭对应自动重试/恢复路径，先消除重复请求与永久等待 |

---

## 3. 最小反例回归矩阵（T01–T12）

> 涉及外部账号、宿主限制与掉电模拟的测试必须在隔离环境、经授权账号与可丢弃数据上执行，**严禁对真实平台制造风控压力**。

| 编号 | 试验场景 | 通过判据 |
| --- | --- | --- |
| **T01** | 混合大小写 BV（如 `BV1xx411c7mD`）、等价 AV/短链、不同 CID、同预设改编码 | 身份不改写；等价项合流；不等价项可区分 |
| **T02** | 两个 MCP + 两个 CLI 并发提交同项（第二项多选 XML 弹幕），提交后断线 | 主媒体仅拉取一份；额外需求不丢；取消从项不杀共享下载；原 `job_id` 可找回 |
| **T03** | Worker 空闲第 30s 边界并发提交；候选启动后未 ready 即退出 | 不丢单、无假 `running`、无双发布者 |
| **T04** | 受限 Job 宿主强关、旧 PID 复用、旧引擎迟到写盘 | `background_guarantee` 符合实测；`LockFileEx` + `lease_epoch` 阻止错误接管 |
| **T05** | 分别在下载、混流、单文件发布后、DB 提交后注入强杀 | 已验证引擎同流续传成立；无效断点隔离；重启对账后账本与文件收敛 |
| **T06** | 目标已存在非应用所有、越权根、重解析点/联接替换、保留设备名、长 emoji UTF-16 路径、磁盘中途满、零字节截断 | 不覆盖、不越界、失败可恢复；损坏资产不显示为完整 |
| **T07** | 合成标记凭据覆盖扫码失败、强杀、回写、拒绝 ACL、注销旧账号 | 敏感值仅在允许内存与受保护 DACL 瞬时载体中；DB/WAL/日志/MCP 零泄漏；旧主体不可获新凭据 |
| **T08** | 缺信息、无字幕、多语言、仅资产、纯文本派生、原生音频 vs 不支持的 P0.5 转码 | 必需/可选语义准确；无字幕 `ai_transcript` 报错不冒充；不支持转码返回 `ERR_CAPABILITY_UNSUPPORTED` |
| **T09** | 两代 MCP 客户端（`2025-11-25` & `2026-07-28`）、`progressToken` 缺省/`0`、重复进度、取消等待、超时与完成竞态 | `stdout` 纯协议；进度满足 ≥500ms 且实质进展递增；结束后无迟到通知；取消等待不取消后台 job |
| **T10** | 模拟首次 `412`/`-352`、连续 3 次延长冷却、`-101`、签名失败、半开 `probe_owner` 崩溃、系统时钟回拨 | 首次即共享冷却；唯一有效探针；离线控制不受阻；无绕过冷却的备用请求 |
| **T11** | 未修补（`3.50.4`）与已修补 SQLite、长读并发短写、检查点与异常重启 | 未修补运行库被拦截禁启多连接 WAL；已修补库通过压力与完整性核验 |
| **T12** | **[Phase 2]** 跨源 A 过滤 B 命中、首跑 500 条、同秒乱序、置顶、旧稿新收藏、分页上限、删除 A 与 `dry_run` | 各源决策独立；游标不越过未处理候选；媒体层仍防重下载 |

### 效率分解指标建议
按“冷启动 → 本地离线受理 → Worker 就绪 → 联网解析 → 首字节 → 有效吞吐 → 归档发布”分解记录 P50/P95、API 请求数、实际媒体网络字节、FFmpeg 调用次数、每卷峰值临时空间、锁等待与空闲退出后残留进程。优先以可判定不变量验收（重复提交 0 新增媒体字节、补字幕 0 新增媒体字节、单次归档无二次整片 remux、无待办且窗口到期后 Worker 退出）。

---

## 4. 历史雷区防回归硬性 Checklist

- [ ] **SQLite 运行库**：CLI/MCP/Worker 全部通过 `sqlite_source_id()` 检查，已拦截 `3.50.4` 与 `3.51.0–3.51.2`；
- [ ] **零 `shell=True`**、零 `0.0.0.0` 无鉴权监听、零硬编码密钥、零第三方遥测/远程停服开关；
- [ ] **无 CDP 导入**：全库与 CLI/MCP 均无 `--import-cdp` 或自动开启浏览器调试端口逻辑；
- [ ] **凭据零泄漏**：仅用 Windows DPAPI 当前用户范围加密私有文件 + 受保护 DACL 独占临时文件（**无 `chmod 0600` 伪安全声明**）；管道脱敏覆盖引擎输出；DB/WAL/日志/MCP 零明文；
- [ ] **授权与路径**：MCP 无自由 `output_root`（仅 `root_id`），全路径过 UTF-16 预算、保留设备名、重解析点/软链/大小写碰撞与防静默覆盖校验；
- [ ] **身份与去重**：BVID 保留原大小写载荷（`COLLATE BINARY`）；活动工作有条件唯一索引；`playurl` 绝不在入队时固化；
- [ ] **进程与恢复**：未混用 `DETACHED_PROCESS` 与 `CREATE_NO_WINDOW`；使用不可继承 `LockFileEx` + 生命周期短互斥 + `lease_epoch` 校验；`staged→validated→publishing→committed` 可强杀对账；
- [ ] **协议与风控**：官方 `mcp` v2 `MCPServer` + `pydantic>=2.12`；`stdout` 纯净；进度 `≥500ms 且实质进展`；首次 `412`/`-352` 即共享冷却 + 唯一 `probe_owner` 半开探测；XML 使用标准库并过滤 XML 1.0 非法控制字符；进度未知返回 `null` 禁 `NaN`/`Inf`。
