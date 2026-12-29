# B 站更新监控方案对比与 Scrapling 联动设计（Phase 2 规范）

> **所属阶段**：**全部属于 Phase 2（延后二期）**。P0 与 P0.5 不编写监控业务、不提前创建监控数据库表、不默认启用任何外部发现源。  
> **核心原则**：“发现只产意图，下载只执行任务”——发现层与下载归档层彻底解耦，并通过联合观察唯一键与同库事务（或持久 Outbox）彻底消除跨源误去重与漏单。

---

## 1. 本机 `D:\scrapling` 只读审查结论

通过只读审查 `D:\scrapling`（未修改任何文件），核实以下事实：

- **环境与习惯**：由 `uv 0.11.24` 管理的隔离 `.venv`（`Python 3.13.14`），内置 `scrapling 0.5.3`、`curl_cffi 0.17.1`、`patchright 1.64.4`、`mcp 2.3.0`、`pydantic 2.14.4`；按需 CLI/MCP 触发，无常驻计划任务。
- **可参考的工程模式**：
  1. **分层请求**：`weibo` 引擎使用 `curl_cffi` 直调 JSON API，强 JS 站点才升级使用 `StealthySession` 浏览器；
  2. **国内直连隔离**：`scrapling.cmd` 注入了 `127.0.0.1:7897` 代理，而国内专用 `weibo.cmd` **清空三项代理变量**；
  3. **置顶跳过逻辑**：核实位于 **`weibo_scraper/weibo_core.py:209–226`**（修正此前误归因到 `filters.py` 的说法）；
  4. **微博数据真实路径与格式**：默认输出为 **`D:\scrapling\weibo\data\posts.json`**（受 `WEIBO_HOME` / `WEIBO_DATA_DIR` 覆写），内容为 JSON 列表（含 `mid`、`date`、`text`、`url`、`pics` 等字段），**并非现成 `DiscoveredItem` NDJSON**；
  5. **关于 CDP Cookie 脚本的说明**：虽然 `D:\scrapling` 内存在 `browser_cookies.py` 示例（其路径先获取浏览器范围 Cookie 再筛选，不宜作最小授权模板），**但 Kilidown 已拍板彻底移除浏览器 CDP 一键导入，不复用该脚本。**

### 用 `D:\scrapling` 直接监控 B 站合适吗？
- **浏览器层（`StealthyFetcher` / Chromium）**：不适合常规轮询（内存与冷启动开销高、依赖 DOM、难以精确早停），仅适合 **Phase 2b** 作为特定异常页的低频兜底。
- **HTTP 层（`curl_cffi`）**：技术同源，适合在 **Phase 2a** 直接内建于 Kilidown 的轻量原生 API 源中。

---

## 2. 四大 B 站更新监控方案客观对比

| 对比维度 | **方案 A：内置轻量 B 站 API 轮询（Phase 2a 主力）** | **方案 B：可选 `D:\scrapling` 子进程（Phase 2b）** | **方案 C：`amtoaer/bili-sync`（不内嵌）** | **方案 D：RSSHub / 通用 RSS（Phase 2c）** |
| --- | --- | --- | --- | --- |
| **部署与依赖** | Python + `curl_cffi` + WBI + 同库 SQLite | 显式启用后探测 `D:\scrapling\.venv`，缺席自动禁用 | 提供多平台独立二进制（无需强绑 Docker），但含自有下载与 DB | 支持手动部署且**可不含 Redis**，但自建 B 站路由仍需维护 Cookie 与代理 |
| **常驻成本** | 无常驻（定时 CLI 跑完退出） | 按需子进程（浏览器模式内存偏高） | 偏向独立常驻服务 | 常驻 Node 服务（可选不含 Redis） |
| **账号共享与解耦** | 100% 复用 Kilidown DPAPI 与共享风控预算 | 协议/进程隔离，最小环境运行 | 独立账号/账本/下载链路，与 Kilidown 功能重叠难拆纯发现 | 账号与 Cookie 维护割裂 |
| **纯发现输出** | ✅ 原生只产观察候选与游标 | ✅ 须适配输出规范清单 | ❌ 一体化下载与刮削 | ✅ 标准 XML（非 B 站源尤佳） |
| **结论** | **默认主力（Phase 2a）** | **低频兜底外挂（Phase 2b）** | 仅借鉴 `-352` 熔断思路，不内嵌 | 仅保留通用轻量 RSS 消费器（Phase 2c） |

---

## 3. 强解耦 `DiscoverySource` 契约与 Phase 2 数据表（修复跨源误去重）

### 3.1 四条硬边界
1. **职责边界**：发现源只输出规范化候选对象与续点游标，不解析 `playurl`、不碰媒体目录。
2. **授权与环境隔离**：`D:\scrapling` 存在不代表自动授权执行外部脚本；外部源默认关闭，由用户显式启用并固定解释器、工作目录、超时与输出体积上限。
3. **跨站凭据隔离**：**严禁把微博文本/图片或任意 RSS URL 直接送入带 B 站凭据的下载器**（当前 `job_items.bvid/cid NOT NULL` 仅适用于 B 站对象；跨站下载需后续独立迁移）。
4. **共享风控叠加**：源级较长冷却可以叠加在 `bilibili:global` 共享冷却之上，**绝不能提前解开共享冷却**；`-101` 挂起关联账号全部源。

### 3.2 Phase 2 迁移新增表（修复原单键 `seen_items` 缺陷）

> 原设计 `seen_items.dedupe_key PRIMARY KEY` 存在致命反例：来源 A 过滤对象 K（`filtered_out`）后，来源 B 授权命中 K 会触发唯一约束冲突；删除 A 更会级联清零记录。**Phase 2 迁移改为联合观察唯一键，并与最终媒体下载去重严格分离：**

```sql
CREATE TABLE discovery_sources (
    source_id              TEXT PRIMARY KEY,
    name                   TEXT NOT NULL,
    provider               TEXT NOT NULL, -- bili_api|scrapling|rss|json_drop
    source_kind            TEXT NOT NULL, -- up_video|dynamic|favorite|season|series|toview|custom
    params_json            TEXT NOT NULL,
    filter_json            TEXT,
    network_mode           TEXT NOT NULL DEFAULT 'direct',
    profile_id             TEXT REFERENCES auth_profiles(profile_id) ON DELETE SET NULL,
    preset_id              TEXT NOT NULL REFERENCES presets(preset_id),
    root_id                TEXT NOT NULL, -- 本机授权根白名单 ID
    first_run_window_hours INTEGER NOT NULL DEFAULT 24,
    poll_interval_sec      INTEGER NOT NULL DEFAULT 1800,
    enabled                INTEGER NOT NULL DEFAULT 0, -- 外部发现源默认关闭
    cursor_json            TEXT,
    lease_owner            TEXT,
    lease_until            TEXT,
    last_run_at            TEXT,
    last_ok_at             TEXT,
    last_status            TEXT NOT NULL DEFAULT 'OK',
    consecutive_err        INTEGER NOT NULL DEFAULT 0,
    cooldown_until         TEXT,
    last_message           TEXT,
    created_at             TEXT NOT NULL,
    updated_at             TEXT NOT NULL
);

CREATE TABLE seen_items (
    source_id      TEXT NOT NULL REFERENCES discovery_sources(source_id) ON DELETE CASCADE,
    platform       TEXT NOT NULL,
    item_id        TEXT NOT NULL COLLATE BINARY,
    event_version  TEXT NOT NULL DEFAULT 'v1',
    rule_version   TEXT NOT NULL DEFAULT 'v1',
    published_at   TEXT,
    first_seen_at  TEXT NOT NULL,
    decision       TEXT NOT NULL, -- enqueued|filtered_out|ignored|unsupported
    job_id         TEXT REFERENCES jobs(job_id) ON DELETE SET NULL,
    PRIMARY KEY (source_id, platform, item_id, event_version)
);
```

### 3.3 游标安全与防漏单规则
1. **同事务落盘（或持久 Outbox）**：同库时应用服务在一次短事务内写入本页 `seen_items` 观察、下载受理意图（`jobs`+`job_inputs`）与安全游标，**提交后再唤醒 Worker**；严禁“先永久标 seen 再调用可能失败的入队”。
2. **源租约与 `dry_run`**：定时任务与 MCP `sync_subscriptions` 必须抢同一源租约（`lease_owner`/`lease_until`）。`dry_run` 不改游标、`seen_items`、outbox 与 job，但实际发出的 HTTP 请求仍计入风控预算。
3. **语义化事件与分页安全**：
   - 投稿按发布事件、收藏/稍后再看看加入时间或稳定顺序、动态须有可下载目标映射；
   - 同时间戳用稳定 ID 补序，置顶（`is_pinned=True`）不推高水位，乱序与迟到使用有限回扫；
   - `max_new_per_source` 用尽时**必须保留未处理候选续点，严禁把游标推进到最新页导致丢单**；
   - 首跑窗口支持 `0`（只登记历史）、`-1`（有限预算全量回填）或正数小时（默认 `24h`）；严禁按列表末尾索引硬取“最新一条”。
4. **Windows 定时任务**：在同一有权访问 DPAPI 保险箱的用户账号下运行，无提权，禁止重叠执行；明确睡眠错过触发、补跑与重试策略。

---

## 4. Phase 2 内部实施顺序（修正版）

| 子阶段 | 接入插件 | 核心交付 |
| --- | --- | --- |
| **Phase 2a** | `BiliApiSource` | 原生 WBI + `curl_cffi` 覆盖 UP 主投稿/动态/收藏夹/合集/稍后再看 + 联合观察键 + 24h 首跑窗口 + Windows 同账号定时触发 |
| **Phase 2b** | `ScraplingSubprocessSource` | 默认关闭；用户显式启用后固定路径/最小环境/超时/体积限额调用 `D:\scrapling\.venv` 输出规范清单（低频异常页兜底） |
| **Phase 2c** | `RssSource` + `JsonDropSource` | 通用轻量 RSS/Atom 消费器；`JsonDropSource` 读取验证完整性与体积限制的本地 `D:\scrapling\weibo\data\posts.json` 列表（非 B 站对象默认仅记录或标不支持） |
