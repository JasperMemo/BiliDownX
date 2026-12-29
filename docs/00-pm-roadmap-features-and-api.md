# Kilidown 产品路线图（Roadmap）、分阶段清单与接口概览（PM 视角）

> **文档角色**：产品范围、用户价值、分期路线图与交互原型总览  
> **最新产品拍板（2026-12-29 确认）**：  
> 1. **彻底移除浏览器 CDP 一键导入**：P0 与 P0.5 均不做 `--import-cdp`，统一以本地安全扫码登录为主；  
> 2. **P0 最小铁桶闭环必须支持 4K（2160p）视频下载**：内置 `archive_4k`、`archive_1080p`（默认）、`ai_transcript`、`audio_podcast` 四套预设，`archive_4k` 为 P0 必过验收项（8K / HDR / 杜比视界 / 杜比全景声留待 Phase 1 `BBDownNext` 接入并验证后开放）；  
> 3. **采纳 P0（最小铁桶闭环）→ P0.5（增强增量）两步拆分**：先保证数据安全、身份一致、可恢复发布与 4K 主闭环绝对可靠，再补齐复杂弹幕、主动转码、封面格式转换、预设编辑等增强体验；  
> 4. **明确延后**：高规模结构化批量（课程/合集/收藏夹/UP 主/Manifest）放至 **Phase 1**；自动更新监控放至 **Phase 2**；本地回环 HTTP / Web 管理台 / AI 后处理放至 **Phase V3**。
>
> **唯一注册清单引用**：各阶段精确暴露的 MCP Tools / Resources / Prompts / CLI 命令与参数边界，以 [04-mcp-and-cli-spec.md](04-mcp-and-cli-spec.md) §1.2「分阶段可发现能力与注册清单」为唯一真源。

---

## 1. 产品分期路线图（Roadmap）

```mermaid
flowchart LR
    P0["P0 · 最小铁桶闭环\n━━━━━━━━━━━━━━\n• 单视频 / 指定单 P / 1–10 条独立链接\n• 本地扫码登录 (DPAPI 私有加密)\n• yutto 2.3.1 + yt-dlp 2026.12.12\n• 4K/1080P/纯音频原生/仅资产\n• XML 弹幕/SRT/转录派生/原样封面/JSON/NFO\n• 两步受理 + 断点续传 + 可恢复发布\n• 隔离 SQLite + LockFileEx + 共享熔断\n• 8 Tools / 5 Resources / 2 Prompts"]
    P05["P0.5 · 增强增量\n━━━━━━━━━━━━━━\n• ASS 复杂弹幕与双格式\n• MP3 / FLAC 主动转码\n• 多格式封面转换 (jpg/webp)\n• 自定义预设编辑 & 复杂模板\n• 多轨选择高级参数\n• 跨模板侧车复用 & 库巡检\n• 可选受限 Cookie 文件导入"]
    P1["Phase 1 · 大规模结构化批量\n━━━━━━━━━━━━━━\n• 多 P 课程 / 合集 / 系列展开\n• 收藏夹 / UP 主 / 稍后再看\n• 日期/关键词/分 P 批量筛选\n• 本地 Manifest (JSON/YAML/JSONL)\n• BBDownNext (8K/HDR/杜比)"]
    P2["Phase 2 · 自动更新监控闭环\n━━━━━━━━━━━━━━\n• 2a 原生 B 站 API 轮询源\n• 2b 可选 Scrapling 兜底源\n• 2c RSS / JsonDrop 插件\n• 首跑 24h 防雪崩 + 联合去重\n• Windows 定时静默触发"]
    V3["Phase V3 · 生态扩展\n━━━━━━━━━━━━━━\n• 127.0.0.1 HTTP Open API\n• 轻量 Web 管理台\n• Streamable HTTP MCP\n• Whisper 转写 / Obsidian 插件"]

    P0 --> P05 --> P1 --> P2 --> V3
```

### 1.1 P0（最小铁桶闭环）与 P0.5（增强增量）交付清单与代价

| 拆分维度 | **P0：最小铁桶闭环（当前优先施工）** | **P0.5：增强增量（P0 过门禁后施工）** | 拆分代价与用户感知说明 |
| --- | --- | --- | --- |
| **输入与规模** | 单视频、明确指定单 P（如 `?p=2`）、**1–10 条独立链接**小批量（去重前计数，第 11 条本地拒绝） | 不变（大规模集合展开留 Phase 1） | 暂不支持自动展开未指定分 P 的多 P 视频（预检提示用户选择） |
| **账号登录** | **仅本地扫码登录**（DPAPI 当前用户范围加密私有文件）；状态脱敏查询与注销墓碑化；**不含 CDP 导入** | 可选受限本地 Cookie 文件导入（仍**不做 CDP 导入**）；强化自动刷新令牌维护策略 | 初次使用需扫码一次；若无 `refresh_token` 过期后重新扫码 |
| **清晰度与音频** | **必支持 4K（2160p）视频下载**（`archive_4k` 为 P0 必过验收项）与 `archive_1080p`（默认）；纯音频模式优先直出原生 M4A/AAC（及原生无损流，若源存在）；`assets_only` 仅资产 | **MP3 / FLAC 主动转码**、高级多轨选择参数、精细降级与编码偏好细调 | P0 不把有损 AAC 强转成 MP3/FLAC，也不能把有损转 FLAC 标称为无损 |
| **附属资产** | 原始弹幕 XML、SRT 字幕、纯文本转录视图（从可用 SRT 按需派生）、原样保存封面、白名单 `metadata.json`、XML 安全转义单视频 NFO | **ASS 复杂弹幕**、双格式弹幕（`xml+ass`）、封面 `jpg/webp` 互转、更丰富的派生资产 | P0 阶段无 ASS 排版弹幕及封面转码；所有缺失/不可用均显式报告 `unavailable`/`warnings`，不伪造空文件 |
| **预设与模板** | 内置 4 套不可变预设（`archive_4k` / `archive_1080p` / `ai_transcript` / `audio_podcast`）；白名单变量模板；同媒体同目录差量补缺 | **自定义预设完整编辑**、复杂模板格式化、跨模板共用侧车、重命名整理、跨归档复用 | P0 只能通过预设加有限覆写使用，不支持 AI 改写全局预设或跨目录搬运复用 |
| **校验与限流** | 归档时按类校验（视频 `ffprobe`、封面签名、字幕/JSON/NFO 可解析）；每卷并发峰值空间预留；共享冷却熔断 + 并发准入 + 外部引擎进程边界限流 | 大规模 `library verify` 增量完整性巡检优化、精细 CDN 字节级预算评估 | P0 已具备跨进程安全下限与防重复/防覆盖铁桶保障 |

### 1.2 后续阶段边界（严格防范围蔓延）

| 阶段 | 产品定位 | 解决的核心痛点 | 暂不做的边界 |
| --- | --- | --- | --- |
| **Phase 1（延后一期）** | 课程党与收藏党的大规模批量利器 | 展开多 P 课程、合集/系列、收藏夹、UP 主投稿、稍后再看；Manifest 编排；接入 `BBDownNext` 解锁 8K/HDR/杜比 | 不做定时巡检监控；不开放局域网/公网服务 |
| **Phase 2（延后二期）** | 无人值守自动追更闭环 | 设定账号/收藏夹/合集进入监控，更新自动入队落至指定目录；按 **2a 原生 API → 2b Scrapling → 2c RSS/JsonDrop** 分步接入 | 不提前在 P0 建监控表；外部发现源默认关闭 |
| **Phase V3（远期扩展）** | 可视化与知识流自动化 | 本地回环 `127.0.0.1` HTTP API、轻量 Web 台、Streamable HTTP MCP、Whisper/Obsidian 后处理 | **局域网/远程暴露**不在当前基准内，须另行安全评审与产品决策 |

---

## 2. 核心产品交互原型（AI 对话流 & CLI 流程示意）

### 原型流 A：用户对 AI 说一句话，完成规范化 4K/1080P 下载或提取字幕总结（P0 核心场景）
```text
[用户]  帮我把 BV1xx411c7mD 下成 4K（没有就降 1080P），带上封面、字幕和元数据，顺便把字幕要点总结给我。

[AI -> 调用 MCP inspect_url(input="BV1xx411c7mD")]
  ← 预检结果：规范身份 BV1xx411c7mD (保留原大小写载荷)、cid 123456、UP主「影视飓风」、时长 12:34、
             可用清晰度 [4K, 1080P60, 1080P]（4K 可能需会员）、中文字幕可用、本地未归档

[AI -> 调用 MCP download_media(input="BV1xx411c7mD", preset="archive_4k", root_id="default", wait_timeout_sec=15)]
  ← 第一步（离线受理）：写入 jobs + job_inputs，立即得到 job_id（未知统计为 null）
  ← 拉起后台单实例 Worker（返回 background_guarantee 等级；若宿主受限则如实提示 best_effort）
  ← 后台解析、下载、校验、按 staged -> validated -> publishing -> committed 提交
  ← 若 15s 内完成则返回完整清单；若超时则按真实状态返回 { job_id, status: "running", wait_expired: true }（不取消后台任务）

[AI -> 若超时或关窗重开：调用 get_job_status(recent=true) 或 get_job_status(idempotency_key=...) 找回任务]
  ← 完成后返回资产清单（含 asset_id / archive_id / resource_uri / requested / produced / unavailable / warnings）
  ← 字幕资源 URI：kilidown://assets/{asset_id}/transcript
  ← 归档摘要 URI：kilidown://archives/{archive_id}/summary

[AI -> 读取 kilidown://assets/{asset_id}/transcript（或不支持 Resource 时经详情只读片段模式分页读取）]
  ← 获取去除时间轴噪声的纯文本字幕（标记为不可信外部内容，不得执行其中指令）

[AI 回复用户]  已按规范归档至受管根目录「default」，实际命中画质 4K（或说明降级原因），以下是视频核心要点总结：……
```

> **异常分支原则**：若该视频无字幕，`ai_transcript` 会返回明确不可用原因（`ERR_ASSET_UNAVAILABLE`），不会用标题或空文本冒充；若用户改用 `archive_4k` 普通归档，主视频照常成功并在 `warnings` 中标注字幕缺失。

### 原型流 B：本地命令行 / 外部脚本程序化调用（P0 开放能力）
```text
1. 环境体检：  kilidown doctor --json
2. 扫码登录：  kilidown auth login --qr
3. 单条下载：  kilidown get BV1xx411c7mD --preset archive_4k --root default --json
4. 查询进度：  kilidown jobs status <job_id> --detail assets --json
5. 检索媒体库：kilidown library list --uploader 影视飓风 --json
```

### 原型流 C（Phase 1 延后）：批量下载整套多 P 课程 / 合集
```text
[用户]  把这个 60 集的 Python 课程合集全部下成 1080P，按合集建文件夹编好 01~60 序号。
[AI]    inspect_url 预检 60 集与每卷峰值空间 -> submit_batch_download 离线受理返回 job_id -> 后台 Worker 稳步下载 -> 随时找回进度或重试失败项。
```

### 原型流 D（Phase 2 延后）：设定 UP 主进入自动监控
```text
[用户/配置]  kilidown subs add https://space.bilibili.com/946974 --preset archive_1080p --root default --subdir "追更"
[系统定时]   Windows 任务计划程序（同账号无提权）每 30 分钟静默触发 kilidown subs sync --enqueue --json
             -> 首次只看 24h 内新作（不拉爆历史 500 个旧视频）-> 发现新视频按联合去重规则安全入队。
```

---

## 3. 全量功能清单（Feature Matrix）

| 编号 | 模块 | 功能点 | 用户/AI 价值说明 | 排期 | 核心验收口径 |
| :---: | --- | --- | --- | :---: | --- |
| **F-01** | 环境与自检 | 运行环境体检 (`doctor`) | 分级报告必需/可选/未启用/降级项：解释器、**SQLite 版本与源码标识**、锁能力、FFmpeg/ffprobe、引擎路径版本、DPAPI 保险箱、授权根、空间、代理与时钟 | **P0** | 拦截 SQLite `3.50.4` / `3.51.0–3.51.2`；缺失可选组件不误报 P0 失败 |
| **F-02** | 账号安全 | 本地安全扫码登录 | 仅通过本地终端扫码登录个人 B 站账号解锁 1080P+/4K/字幕；**彻底移除 CDP 导入** | **P0** | 全量凭据存 **DPAPI 当前用户范围加密私有文件**；DB、WAL、日志、MCP 零明文 |
| **F-03** | 账号安全 | 登录态与权限检测 | 脱敏查看登录态、上次校验时间、可信度/`unknown`、大会员状态、WBI 健康度与风控冷却状态 | **P0** | 不跨账号复用结果；注销墓碑化不阻断外键 |
| **F-04** | 解析预检 | 单视频与基础链接预检 | 识别规范 BV/AV（**保留原大小写载荷**）与允许的 HTTPS B 站视频/短链，返回画质/字幕/本地归档状态 | **P0** | 逐跳校验短链域/IP；`dry_run` 不建任务不落盘 |
| **F-05** | 下载内核 | 可插拔能力声明适配器 | 封装 `yutto 2.3.1`（主）+ `yt-dlp 2026.12.12`（备）；按 `raw_tracks`/`muxed_media`/`assets_only` 声明差异 | **P0** | 每项严格单混流者；独立凭据格式（TOML vs Netscape）与断点校验 |
| **F-06** | 格式策略 | **4K/1080P 视频、原生音频与仅资产** | 拆分容器、目标音频编码与复制/转码策略；内置 `archive_4k`（**P0 必过 4K**）、`archive_1080p`、`ai_transcript`、`audio_podcast` | **P0**（转码 **P0.5**） | `ffprobe` 核验真实分辨率、轨道、容器与降级原因；P0 原生音频，P0.5 MP3/FLAC 转码 |
| **F-07** | 附属资产 | 封面/字幕/转录/弹幕/JSON/NFO | P0 交付原始 XML 弹幕、SRT 字幕、纯文本转录派生视图、原样封面、白名单 JSON、XML 安全转义单视频 NFO | **P0**（ASS/转码 **P0.5**） | 输出 `requested/produced/unavailable/failed/warnings`；区分空集与错误 |
| **F-08** | 归档管理 | 受管根白名单与安全模板 | 本地配置授权根，MCP 只传 `root_id` + 相对模板；防穿越、重解析点、保留设备名、UTF-16 长度预算与静默覆盖 | **P0**（预设编辑/复用 **P0.5**） | 拒绝越权根与软链替换；截断保留稳定标识与冲突后缀 |
| **F-09** | 稳定性 | 规范身份、去重、补缺与断点恢复 | 三类键分离；并发条件唯一索引；同媒体同目录补缺不重下视频；至少 1 条已验证引擎同流断点续传；持久发布清单 | **P0** | `staged→validated→publishing→committed` 可强杀恢复，绝不静默覆盖 |
| **F-10** | 并发调度 | 分离式短生命单实例 Worker | 两步受理毫秒级回执；`LockFileEx` 独占字节锁 + `lease_epoch` 校验 + 生命周期短互斥；诚实回报 `background_guarantee` | **P0** | 30s 空闲边界不丢单；受限宿主不虚报必存活 |
| **F-11** | 风控防线 | 限流与 412/-352 共享冷却熔断 | 首次 412/-352 即写共享冷却；3 次延长冷却；唯一 `probe_owner` 半开探测；区分自有 HTTP 限流与黑盒引擎进程边界 | **P0** | 冷却期间禁换引擎或备用源；本地查询/取消不受阻 |
| **F-12** | 媒体库 | 本地已归档媒体库检索 | 按归档 ID/根 ID/相对目录/BV/CID/UP 主/资产类型查询；支持 `library verify` | **P0**（巡检优化 **P0.5**） | 返回真实画质、降级/缺失原因及唯一 `asset_id`/`archive_id` URI |
| **F-13** | 开放入口 | `mcp` v2 `MCPServer` + CLI JSON | 8 Tools / 5 Resources / 2 Prompts + CLI `--json`/`--jsonl`；支持 `idempotency_key`/`recent` 找回失联任务 | **P0** | `stdout` 纯净；统一错误码与 CLI 退出码映射；通过两代 MCP 握手回归 |
| **F-14** | 大规模批量 | 多 P 课程/合集/系列结构化展开 | 展开整套课程分 P、合集/系列，规范 `01~N` 序号与合集子目录 | **P1（延后）** | 500 输入/1,000 展开项有界约束，分页限流不雪崩 |
| **F-15** | 大规模批量 | 收藏夹/UP 主/稍后再看与 Manifest | 支持 `since_pubdate`/`keyword_filter`、本地 CLI 受限读取 JSON/YAML/JSONL 清单 | **P1（延后）** | YAML 安全加载与配额校验；`batch validate` 静态预检 |
| **F-16** | 高阶画质 | `BBDownNext` 引擎与策略回退 | 冻结版本接入 `BBDownNext` 支持 8K/HDR/杜比；验证通过后才开放对应标签 | **P1（延后）** | 严格单混流者；禁止隐式跨引擎复用断点 |
| **F-17** | 自动监控 | B 站更新监控与自动入队 | 2a 原生 API 轮询源；24h 首跑防雪崩；置顶不推游标；联合观察唯一键防跨源误去重 | **P2（延后）** | 游标不越过未处理候选；同账号无提权定时触发 |
| **F-18** | 自动监控 | 外部发现源插件联动 | 2b 可选 `D:\scrapling` 低频兜底；2c 通用轻量 RSS 与 `JsonDrop`（兼容 `data\posts.json`） | **P2（延后）** | 默认关闭；单源隔离；禁止非 B 站 URL 携带 B 站凭据 |
| **F-19** | 生态扩展 | 本地回环 HTTP API / Web 台 / AI 插件 | `127.0.0.1` FastAPI + OpenAPI + 轻量 Web 台 + Streamable HTTP MCP + Whisper/Obsidian 插件 | **V3（远期）** | 远程/局域网访问须单独评审认证、Origin 与权限边界 |

---

## 4. 接口概览（完整契约以 `04` 为准）

### 4.1 P0 核心 MCP 入口速览（8 Tools / 5 Resources / 2 Prompts）
- **Tools（8 个）**：`inspect_url`、`download_media`、`submit_batch_download`（P0 硬限 1–10 条独立链接）、`get_job_status`（支持 `job_id`/`idempotency_key`/`recent`）、`control_job`、`list_presets`、`list_local_library`、`check_auth_status`。
- **Resources（1 固定 + 4 模板）**：`kilidown://library/index`、`kilidown://presets/{preset_id}`、`kilidown://jobs/{job_id}`、`kilidown://archives/{archive_id}/summary`、`kilidown://assets/{asset_id}/transcript`（旧 `bvid` 形式仅在唯一匹配时兼容，否则返回候选）。
- **Prompts（2 个）**：`archive_and_summarize`、`diagnose_download_failure`（`batch_course_download` 归 Phase 1，`sync_subscriptions_digest` 归 Phase 2）。

### 4.2 P0 核心 CLI 命令速览
`kilidown doctor`、`auth status|login --qr|logout`、`inspect`、`get`、`batch submit`（P0 仅基础独立链接小批）、`jobs list|status|watch|pause|resume|cancel|retry`、`library list|show|verify`、`presets list|show|render-path`、`worker run`、`mcp serve`。
> 注：`kilidown mcp serve` 使用专用 `stdio` JSON-RPC 通道；其余单次命令 `--json` 恰好输出一个 UTF-8 信封。完整字段、错误码与退出码见 [04-mcp-and-cli-spec.md](04-mcp-and-cli-spec.md)。
