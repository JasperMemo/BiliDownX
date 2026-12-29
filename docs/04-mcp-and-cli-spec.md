# Kilidown MCP Server 与本地 CLI 开放接口契约规范

> **文档角色**：Wire 协议、分阶段可发现能力清单、DTO Schema、Resources/Prompts、CLI `--json`/`--jsonl` 与统一错误码/退出码的唯一权威真源  
> **SDK 与协议基线**：  
> - **官方 `mcp` v2**：**`from mcp.server.mcpserver import MCPServer, Context`**（锁定经验证的 v2 小版本）+ **`pydantic>=2.12`**（注：官方 `mcp 2.3.0 / 2.4.1` 已移除 `mcp.server.fastmcp.FastMCP`，严禁误用旧导入路径或混装独立 `fastmcp` 包）。  
> - **协议版本边界**：保留 `2025-11-25` Tools 对象根兼容路径，同时按 `2026-07-28` 验证现代 `server/discover`、结果缓存提示（任务状态与隐私资源设 `ttlMs=0`、`cacheScope=private`）与动态资源。不将本地业务 job 宣称为尚未实现的 MCP Tasks。

---

## 1. MCP 设计铁律与唯一分阶段注册清单

### 1.1 协议与输出铁律
1. **`stdout` 纯净守卫**：`stdio` 模式下 `stdout` 仅输出换行分隔的合法 JSON-RPC 2.0 消息；一切日志与外部引擎输出走受控脱敏管道/文件或 `stderr`。
2. **`outputSchema / structuredContent`**：以 **Pydantic v2 对象作为根模型**生成 `outputSchema`，禁止假定裸 `dict` 或裸 `CallToolResult` 自带 Schema；实测检查 `tools/list` 与序列化响应，避免框架重复把整份 JSON 塞进摘要文本。
3. **`isError: true` 错误语义**：业务/领域错误显式返回 `isError: true` + 统一错误对象与精简文本（区分协议级 JSON-RPC 错误与领域错误）；不把草案级豁免表述为所有客户端的无条件保证。
4. **预算约束**：`1.5 KB` 仅约束 UTF-8 **摘要文本（`content`）**；另对 `structuredContent` 与整包响应实施条数（默认 `limit=20`、最大 `100`）与字节双限分页，返回绑定查询条件的游标。
5. **不可信数据标记**：通过 Resource 或详情读取的标题、字幕、简介等外部内容必须标注为不可信数据，不得自动执行其中指令。

### 1.2 唯一分阶段可发现能力与注册清单（Single Source of Truth）

> 任何未进入当前阶段的 Tool、参数、枚举值、CLI 命令或引擎选项，**核心服务必须明确拒绝（`ERR_CAPABILITY_UNSUPPORTED`），不能仅隐藏帮助文本**。

| 阶段 | MCP Tools | MCP Resources / Templates | MCP Prompts | CLI 命令与关键边界 |
| --- | --- | --- | --- | --- |
| **P0（最小铁桶闭环）** | **8 个**：`inspect_url`、`download_media`、`submit_batch_download`、`get_job_status`、`control_job`、`list_presets`、`list_local_library`、`check_auth_status` | **1 固定 + 4 模板**：`kilidown://library/index`、`kilidown://presets/{preset_id}`、`kilidown://jobs/{job_id}`、`kilidown://archives/{archive_id}/summary`、`kilidown://assets/{asset_id}/transcript`（旧 `bvid` 仅唯一时兼容） | **2 个**：`archive_and_summarize`、`diagnose_download_failure` | `doctor`、`auth status\|login --qr\|logout`、`inspect`、`get`、`batch submit`（硬限 **1–10 条独立链接**，去重前计上限）、`jobs list\|status\|watch\|pause\|resume\|cancel\|retry`、`library list\|show\|verify`、`presets list\|show\|render-path`、`worker run`、`mcp serve`。<br>**硬边界**：仅明确单 P（未指定分 P 时预检提示选择）；仅 `yutto`/`yt_dlp`/明确策略 `auto`；**必支持 4K（`archive_4k`）**，不显示 8K/HDR/杜比标签；**无 CDP 导入**；无删除工具；无 ASS 复杂弹幕/主动 MP3&FLAC 转码。 |
| **P0.5（增强增量）** | 保持 8 个（扩展可选参数） | 保持 5 个 | 保持 2 个 | 开放 ASS 弹幕与双格式、MP3/FLAC 主动转码、封面格式转换、自定义预设编辑与复杂模板、高级多轨选择、跨模板侧车复用、可选受限本地 Cookie 文件导入（**仍无 CDP 导入**）。 |
| **Phase 1（大规模批量）** | 保持 8 个（放开集合展开参数） | 保持 5 个 | **+1**：`batch_course_download` | 开放多 P/合集/系列/收藏夹/UP 主/稍后再看展开、`parts`/`since_pubdate`/`keyword_filter`、本地 CLI 受限 Manifest（`500` 输入/`1,000` 展开项上限）与 `batch validate`、`BBDownNext`（验证通过后才开放 8K/HDR/杜比标签）。 |
| **Phase 2（自动监控）** | **+1**：`sync_subscriptions` | 可按需增订阅只读状态资源 | **+1**：`sync_subscriptions_digest` | 增加 `subs list\|add\|remove\|health\|sync`；内部路线 2a 原生 → 2b Scrapling → 2c RSS/JsonDrop（外部源默认关闭）。 |
| **V3（远期）** | 按需扩展 | 按需扩展 | 按需扩展 | 本地回环 `127.0.0.1` HTTP API / Web 台 / Streamable HTTP MCP（局域网/远程暴露须另行评审认证与权限）。 |

---

## 2. MCP Tools 完整契约

### 2.1 Wire Annotations（使用官方 v2 真实别名）

| Tool 名称 | `readOnlyHint` | `idempotentHint` | `destructiveHint` | `openWorldHint` | 说明 |
| --- | :---: | :---: | :---: | :---: | --- |
| `inspect_url` | `true` | `true` | `false` | `true` | 只读预检（访问 B 站） |
| `download_media` | `false` | `true`\* | `false` | `true` | \*仅重放相同 `idempotency_key` 时幂等，不产生重复副作用 |
| `submit_batch_download` | `false` | `true`\* | `false` | `true` | P0 硬限 1–10 条独立输入，离线受理 |
| `get_job_status` | `true` | `true` | `false` | `false` | 支持 `job_id` / `idempotency_key` / `recent` 互斥找回 |
| `control_job` | `false` | `true` | `false` | `true` | 含 `retry_failed` 可能重新触发远端请求，保守标 `openWorldHint=true` |
| `list_presets` | `true` | `true` | `false` | `false` | 只读预设 |
| `list_local_library` | `true` | `true` | `false` | `false` | 只查索引（访问文件片段时再校验授权与存在性） |
| `check_auth_status` | `true` | `true` | `false` | `true` | 脱敏体检；`verify_remote=true` 时访问远端 |
| `sync_subscriptions` | `false` | `true` | `false` | `true` | **[Phase 2 才注册]** |

### 2.2 统一字段映射与共享 DTO Schema（`$defs`）

跨文档字段统一口径：`preset`（预设 ID，对应 DB `preset_id`）、`engine`（请求策略，对应 DB `engine_policy`；结果字段用 `engine_used`）、`progress_percent`（`number | null`，未知为 `null`）、`duration_sec`（整数秒）、`uploader_mid`（字符串）、`pubdate`（ISO-8601 UTC 字符串）、`lang`（BCP-47 或平台语言码）。

```json
{
  "$defs": {
    "FormatOverride": {
      "type": "object",
      "additionalProperties": false,
      "properties": {
        "mode": { "type": "string", "enum": ["video", "audio_only", "assets_only"] },
        "container": { "type": "string", "enum": ["mp4", "mkv", "m4a", "flac", "mp3"] },
        "quality": { "type": "string", "enum": ["4k", "1080p60", "1080p", "720p", "480p", "best", "worst"] },
        "allow_downgrade": { "type": "boolean" },
        "codec_preference": { "type": "string", "enum": ["auto", "avc", "hevc", "av1"] },
        "audio_codec": { "type": "string", "enum": ["aac", "flac", "mp3", "opus"] },
        "audio_policy": { "type": "string", "enum": ["copy", "transcode"] },
        "engine": { "type": "string", "enum": ["auto", "yutto", "yt_dlp"] }
      }
    },
    "AssetsOverride": {
      "type": "object",
      "additionalProperties": false,
      "properties": {
        "cover": { "type": "string", "enum": ["none", "original", "jpg", "webp"] },
        "subtitles": { "type": "string", "enum": ["none", "srt"] },
        "subtitle_langs": { "type": "array", "items": { "type": "string", "maxLength": 32 }, "maxItems": 10 },
        "danmaku": { "type": "string", "enum": ["none", "xml", "ass", "both"] },
        "metadata_json": { "type": "boolean" },
        "nfo": { "type": "boolean" }
      }
    },
    "AssetReportItem": {
      "type": "object",
      "additionalProperties": false,
      "required": ["kind", "format", "required", "availability_status"],
      "properties": {
        "asset_id": { "type": ["string", "null"] },
        "archive_id": { "type": ["string", "null"] },
        "kind": { "type": "string", "enum": ["video", "audio", "cover", "subtitle", "danmaku", "metadata_json", "nfo"] },
        "format": { "type": "string" },
        "lang": { "type": "string" },
        "track_id": { "type": "string" },
        "required": { "type": "boolean" },
        "availability_status": { "type": "string", "enum": ["produced", "unavailable", "failed", "missing", "corrupted"] },
        "unavailable_reason": { "type": ["string", "null"] },
        "root_id": { "type": ["string", "null"] },
        "relative_path": { "type": ["string", "null"] },
        "bytes": { "type": ["integer", "null"], "minimum": 0 },
        "resource_uri": { "type": ["string", "null"] }
      }
    },
    "AssetSummary": {
      "type": "object",
      "additionalProperties": false,
      "required": ["requested", "produced", "unavailable", "failed", "warnings"],
      "properties": {
        "requested": { "type": "array", "items": { "type": "string" } },
        "produced": { "type": "array", "items": { "$ref": "#/$defs/AssetReportItem" } },
        "unavailable": { "type": "array", "items": { "$ref": "#/$defs/AssetReportItem" } },
        "failed": { "type": "array", "items": { "$ref": "#/$defs/AssetReportItem" } },
        "warnings": { "type": "array", "items": { "type": "string" } }
      }
    },
    "ErrorEnvelope": {
      "type": "object",
      "additionalProperties": false,
      "required": ["code", "category", "message", "retryable", "retry_initiator"],
      "properties": {
        "code": { "type": "string" },
        "reason": { "type": ["string", "null"] },
        "category": { "type": "string" },
        "message": { "type": "string" },
        "retryable": { "type": "boolean" },
        "retry_initiator": { "type": "string", "enum": ["none", "system", "user"] },
        "retry_after_sec": { "type": ["integer", "null"], "minimum": 0 },
        "suggested_action": { "type": ["string", "null"] },
        "details": { "type": "object" }
      }
    }
  }
}
```
> 注：P0 阶段 `transcode`、`jpg/webp` 转换、`ass/both` 弹幕、`mp3/flac` 主动转码提交时返回 `ERR_CAPABILITY_UNSUPPORTED`（将在 P0.5 开放）；`8k` / `bbdown_next` 在 P0 拒绝（将在 Phase 1 验证通过后开放）。`assets_only` 拒绝无意义媒体参数与空资产集。实际 Schema 由 L2 Pydantic v2 模型**单源自动生成**，上线前须通过真实 `tools/list` 快照对比验收。

### 2.3 核心 Tools 输入 / 输出契约（P0）

#### 1) `inspect_url`
- **入参**：`input: str`（必填，限长 512，规范 BV/AV/单 P/HTTPS B 站短链）、`include_formats: bool = true`、`limit: int(1..50) = 20`、`cursor: str | None`、`profile_id: str | None`。
- **出参**：`source_kind`、`canonical_url`、`bvid`（保留原大小写载荷）、`title`、`uploader`、`uploader_mid`、`total_items`、`available_qualities[]`（仅反映实际探测且当前阶段支持的选项）、`available_codecs[]`、`available_subtitle_langs[]`、`vip_required_qualities[]`、`requires_part_selection: bool`（未指定分 P 的多 P 视频为 `true`）、`items[{ bvid, cid, p_index, title, duration_sec, pubdate, already_archived }]`、`next_cursor`。

#### 2) `download_media`
- **入参**：`input: str`（必填）、`preset: str = "archive_1080p"`、`format?: FormatOverride`、`assets?: AssetsOverride`、`root_id?: str`（默认本机配置默认根；**禁止自由传入 `output_root` 绝对路径**）、`naming_template?: str`（相对白名单模板）、`idempotency_key?: str`、`skip_existing: bool = true`、`dry_run: bool = false`、`wait_timeout_sec: int(0..30) = 0`（总预算含锁等待）、`profile_id?: str`。
- **出参**：`job_id`（`dry_run` 为 `null`）、`status`（`"completed" | "skipped" | "queued" | "resolving" | "running" | "retry_wait" | "pausing" | "paused" | "cancel_requested" | "cancelled" | "needs_resume" | "partial_failed" | "failed" | "dry_run"`）、`wait_expired: bool`、`resolution_complete: bool`、`accepted_inputs: int`、`worker_state`（`"warming" | "ready" | "failed" | "idle" | null`）、`background_guarantee`（`"verified_detached" | "best_effort" | "host_bound" | null`）、`dedup_hit: bool`、`requested_quality`、`resolved_quality`、`downgrade_reason`、`archive_id`、`asset_summary: AssetSummary | null`、`poll_after_sec: int | null`、`summary: str`（≤1.5KB）、`next_actions: str[]`。

#### 3) `submit_batch_download`（P0 简版：1–10 条独立链接）
- **入参**：`inputs: list[str]`（P0 必填，**1–10 条独立输入，去重前计上限，第 11 条本地拒绝**；P1 才开放 `manifest_path` / `max_items` / `since_pubdate` / `keyword_filter`）、`preset?: str`、`format?: FormatOverride`、`assets?: AssetsOverride`、`root_id?: str`、`naming_template?: str`、`idempotency_key?: str`、`concurrency: int(1..4) = 2`、`skip_existing: bool = true`、`dry_run: bool = false`、`label?: str`、`profile_id?: str`。
- **出参（两步受理离线回执）**：`job_id`、`status`、`accepted_inputs: int`、`resolution_complete: bool`、`total_discovered: int | null`（解析完成前为 `null`）、`enqueued_items: int | null`、`skipped_existing: int | null`、`worker_state`、`background_guarantee`、`poll_after_sec: int`、`job_resource_uri`。

#### 4) `get_job_status`（支持找回失联任务）
- **入参（互斥定位）**：三选一：`job_id?: str` | `idempotency_key?: str` | `recent?: bool`（返回最近任务摘要，支持 `limit` 默认 10）。辅参数：`detail_level: "summary" | "items" | "assets" = "summary"`、`item_status_filter?: "all" | "queued" | "running" | "retry_wait" | "pausing" | "paused" | "publishing" | "completed" | "skipped" | "failed" | "cancelled"`、`limit: int(1..100) = 20`、`cursor?: str`。
- **出参**：`job_id`、`label`、`desired_state`、`status`、`resolution_complete`、`progress_percent: float | null`、`counts: { accepted_inputs, unresolved_inputs, failed_inputs, queued, running, retry_wait, pausing, paused, publishing, completed, skipped, failed, cancelled }`（分桶与总数严格对齐）、`rate_limit_state`、`retry_after_sec: int | null`、`background_guarantee`、`items[]`（含 `asset_summary`、`engine_used`、`resume_status`、`error`）、`recent_jobs[]`、`next_cursor`。

#### 5) `control_job`
- **入参**：`job_id: str`（必填）、`action: "pause" | "resume" | "cancel" | "retry_failed"`（必填）、`item_ids?: str[]`（越界/异 job item ID 原子拒绝）。
- **出参**：`job_id`、`action`、`accepted_desired_state`（已接受意图）、`current_status`（当前真实生效状态）、`affected_items: int`、`noop: bool`（重复控制返回无操作）。

#### 6) `list_presets` / `list_local_library` / `check_auth_status`
- `list_presets({ include_template?: bool })` → `{ default_preset_id, presets[] }`（仅显示当前阶段支持项）
- `list_local_library({ query?, uploader?, collection?, bvid?, cid?, archive_id?, root_id?, relative_dir?, asset_kind?, read_asset_id?, text_offset?, text_max_chars?, limit?, cursor? })` → 按归档分组返回 `{ total, entries[{ archive_id, bvid, cid, p_index, title, uploader, root_id, relative_dir, requested_quality, resolved_quality, downgrade_reason, asset_summary, summary_uri, transcript_uri }], text_slice?: { asset_id, untrusted_content: true, view_mode, text, next_offset }, next_cursor }`。
  > **无 Resource 宿主兜底**：传入 `read_asset_id` 即可在 `list_local_library` 内安全分页读取有界只读字幕/元数据文本片段（含起点、最大字符与 `next_offset`），不暴露任意磁盘读取。
- `check_auth_status({ profile_id?, verify_remote?: bool = false })` → `{ profile_id, authenticated, auth_source, refresh_capable, username_masked, vip_status, cookie_health, last_verified_at, confidence, wbi_ready, rate_limit_state, circuit_open_until, probe_state, disk_volumes[], engines[{ id, available, version, capabilities, missing_reason }] }`（严格脱敏，未知状态返回 `"unknown"`）。

---

## 3. MCP Resources、Prompts、Progress 与 Cancellation

### 3.1 Resources / Resource Templates（1 固定 + 4 模板）

| URI / Template | MIME Type | 缓存策略 | 说明 |
| --- | --- | --- | --- |
| `kilidown://library/index` | `application/json` | `ttlMs=0, cacheScope=private` | 媒体库总览与有界近期归档索引（无全量个人历史倾倒） |
| `kilidown://presets/{preset_id}` | `application/json` | 只读可缓存 | 指定预设完整参数与模板示例 |
| `kilidown://jobs/{job_id}` | `application/json` | `ttlMs=0, cacheScope=private` | 紧凑版任务实时状态快照 |
| `kilidown://archives/{archive_id}/summary` | `application/json` | `ttlMs=0, cacheScope=private` | 标准化脱敏元数据 JSON（**旧 `bvid` URI 仅唯一时兼容，否则返回候选**） |
| `kilidown://assets/{asset_id}/transcript` | `text/plain` | `ttlMs=0, cacheScope=private` | 去时间轴纯文本字幕视图（标记为不可信内容，长文本分块；无可用字幕则返回明确不可用状态） |

> 用不透明 `asset_id` / `archive_id` 作路径段并校验，绝不把本地绝对路径编码进 URI。

### 3.2 Prompts
- **P0（2 个）**：
  - `archive_and_summarize(url, preset="ai_transcript")`：`inspect_url` → 提交/等待 → 选轨 → 读 `transcript`（无时间轴时不要求模型编造时间戳；无字幕明确说明不可用）。
  - `diagnose_download_failure(job_id)`：聚合错误码 + `check_auth_status`；**共享冷却期内严禁建议自动换引擎或备用源重试**。
- **Phase 1（+1）**：`batch_course_download`
- **Phase 2（+1）**：`sync_subscriptions_digest`

### 3.3 Progress 节流与 Cancellation
- **`progressToken`**：经 `Context.report_progress` 发送，仅当请求携带 token 时发送（`0` 是合法值）；**严格满足 `间隔 ≥ 500ms 且确有实质进展`（非“或”）**；数值单调递增、结束后停止、未知总量省略 `total`、重试不回退已发进度；后台 job 不沿用已结束请求的 token。
- **`notifications/cancelled`**：默认仅取消本次等待/调用并释放资源，**不向后台发送持久取消**；提交点竞态要么回滚要么可凭 `idempotency_key`/`recent` 找回；只有 `control_job(action="cancel")` 修改持久控制意图。被取消后不得强行向已关闭 stdio 回包。

---

## 4. 本地 CLI 开放接口规范

### 4.1 P0 子命令树（已移除 `--import-cdp`）

```text
kilidown
├── doctor [--json]                                  # 分级检测必需/可选/未启用/降级（必验 SQLite 源码标识）
├── auth
│   ├── status [--profile <id>] [--verify] [--json]
│   ├── login --qr [--profile <id>] [--json]         # 交互二维码仅终端显示，票据绝不进日志/JSON/MCP
│   └── logout [--profile <id>] [--json]
├── inspect <input> [--json]
├── get <input> [--preset <id>] [--root <root_id>] [--dry-run] [--wait <sec>] [--watch] [--json|--jsonl]
├── batch submit [inputs...] [--stdin] [--root <root_id>] [--preset <id>] [--json|--jsonl]
│   # P0 硬限 1–10 条独立链接；stdin / 位置参数 / Manifest(P1) 互斥
├── jobs
│   ├── list [--status <st>] [--json]
│   ├── status <job_id> [--detail summary|items|assets] [--json]
│   ├── watch <job_id> [--jsonl]                     # 可合并状态快照流，慢读端不影响下载
│   ├── pause | resume | cancel <job_id> [--json]
│   └── retry <job_id> [--item <id>...] [--json]
├── library
│   ├── list | show <id> | verify [--json]
├── presets
│   ├── list | show <id> | render-path <preset_id> <input> [--root <root_id>] [--json]
├── worker run [--idle-exit-sec 30]
└── mcp serve [--profile <id>] [--db <trusted_path>] [--readonly]
    # 专用 stdio JSON-RPC 协议通道，不适用 --json 信封
```

### 4.2 `--json` 信封与 `--jsonl` 语义
- 除 `mcp serve` 外，单次命令 `--json` **恰好输出一个 UTF-8 JSON 信封**（参数解析失败也必须截获 Typer/Click 默认文本路径，返回 `ERR_INVALID_INPUT` 信封），字段为 `{ schema_version, ok, command, data, error, meta }`（`data` 与 `error` 互斥）。
- `--jsonl` 定义为**可合并状态快照**（带 `seq` 单调版本、`job_id`、`item_id`、`timestamp`、`status`/`stage`、`progress_percent` 与终态事件）；慢读端丢帧或断开不得阻塞下载 Worker。
- **退出码语义区分**：
  - 受理或查询命令本身成功退出 **`0`**（即便所查询 job 状态为 `failed`）；
  - `get --wait/--watch` 或 `jobs watch` 等带等待语义的命令：完成/全跳过退出 `0`，失败返回对应错误码，`partial_failed` 返回独立聚合码 `70`，客户端等待超时返回 `71`（`wait_expired` + 可找回 `job_id`）；Ctrl+C 中止观察默认不取消后台任务。

---

## 5. 统一错误码与 CLI 退出码矩阵（三端共用）

| 错误码 | 类别 | 可重试 / 发起方 | CLI 退出码 | 说明与典型处理 |
| --- | --- | :---: | :---: | --- |
| `ERR_INVALID_INPUT` | `validation` | 否 / `none` | `2` | URL/BV/参数/数量超限/互斥参数非法 |
| `ERR_VALIDATION_FAILED` | `validation` | 否 / `none` | `3` | 幂等键冲突（同键异请求）、Schema 或状态前提不满足 |
| `ERR_CAPABILITY_UNSUPPORTED` | `validation` | 否 / `none` | `4` | 请求当前阶段未开放或引擎不支持的能力（如 P0 请求 8K/ASS/MP3 转码） |
| `ERR_NOT_FOUND` | `validation` | 否 / `none` | `10` | 视频已删/私密或 `job_id`/`preset_id`/`archive_id` 不存在 |
| `ERR_ALREADY_EXISTS` | `conflict` | 否 / `none` | `11` | 非幂等模式目标已存在 |
| `ERR_PUBLISH_CONFLICT` | `conflict` | 否 / `user` | `12` | 目标存在未知非应用所有文件，拒绝静默覆盖，保留双方 |
| `ERR_AUTH_REQUIRED` | `auth` | 否 / `user` | `20` | 需登录（1080P+/4K/字幕） |
| `ERR_AUTH_EXPIRED` | `auth` | 否 / `user` | `21` | `-101` 或登录态失效，仅挂起关联账号任务，提示扫码续登 |
| `ERR_VIP_REQUIRED` | `entitlement` | 否 / `user` | `22` | 大会员/单独购买权限不足（reason 区分 `vip` vs `paid`） |
| `ERR_AUTH_PROFILE_MISSING` | `auth` | 否 / `user` | `23` | 指定 profile 不存在或已注销 |
| `ERR_RATE_LIMITED_412` | `upstream_risk` | 是 / `system` | `30` | HTTP 412，立即写入共享冷却熔断 |
| `ERR_RISK_CONTROL_352` | `upstream_risk` | 是 / `system` | `31` | 业务码 `-352`，立即写入共享冷却熔断 |
| `ERR_WBI_SIGN_FAILED` | `upstream_risk` | 是 / `system` | `32` | 签名失效/时钟漂移（独立分类，不误当风控） |
| `ERR_NETWORK_TIMEOUT` | `network` | 是 / `system` | `40` | DNS/TLS/连接超时，有界总预算重试 |
| `ERR_REGION_BLOCKED` | `upstream` | 否 / `none` | `41` | 地区版权限制 |
| `ERR_ASSET_UNAVAILABLE` | `upstream` | 否 / `user` | `42` | 目标无可用字幕/弹幕等必需资产（如 `ai_transcript` 无字幕） |
| `ERR_ENGINE_MISSING` | `environment` | 否 / `user` | `50` | 所选下载引擎缺失或版本不兼容 |
| `ERR_FFMPEG_MISSING` | `environment` | 否 / `user` | `51` | `ffmpeg`/`ffprobe` 缺失 |
| `ERR_WORKER_START_FAILED` | `environment` | 是 / `user` | `52` | 后台 Worker 拉起或 ready 超时（保留已受理 `job_id`） |
| `ERR_STORAGE_BUSY` | `storage` | 是 / `system` | `53` | SQLite 写锁繁忙超时（有界退避后返回） |
| `ERR_DISK_FULL` | `storage` | 否 / `user` | `60` | 卷峰值存活空间不足，停止增长保留暂存 |
| `ERR_PATH_INVALID` | `storage` | 否 / `none` | `61` | 越权根、穿越、保留设备名、重解析点或超 UTF-16 预算 |
| `ERR_PARTIAL_FAILURE` | `aggregate` | 是 / `user` | `70` | 等待模式下任务终态为 `partial_failed` |
| `ERR_WAIT_EXPIRED` | `control` | 是 / `user` | `71` | 观察/短等预算耗尽，任务仍在后台执行（附 `job_id`） |
| `ERR_CANCELLED` | `control` | 仅人工 / `user` | `130` | 主动取消（禁止系统自动重试） |
| `ERR_INTERNAL` | `internal` | 否 / `none` | `1` | 未预期内部异常（脱敏写入日志） |
