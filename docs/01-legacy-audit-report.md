# 双源旧项目深度审计与对比评审报告

> **审计对象（只读拉取/解包至工作区之外 `D:\Bilidown_src`）**：
> 1. **桌面端样本（`D:\Bilidown`）**：王子周棋洛 `Bilidown v1.2.7`（Electron 13.6.9）、社区复活版 `MLChinoo/bilidown-reborn`（基于 `v1.2.6` 最小热补丁）、历史 Web 参考 `firstack-it/bilidown-web`（Spring Boot + Vue 2）；
> 2. **Web 端样本（`D:\bilidown_Windows_x86_64`）**：`iuroc/bilidown`（备份仓库 `gy520187/bilidown`，Go 1.23 + VanJS + SQLite，含订阅/推送/WBI/Docker 无头扩展）。
>
> **证据强度说明**：本报告基于**静态源码与解包样本只读抽查**。文中列出的高危字符串/配置/函数证明风险路径在样本中静态存在，不代表本次审计期间实际触发了网络遥测或攻击利用；各关键断言均附已核对样本定位，后续引用时请区分“静态发现”与“运行时实测”。

---

## 1. 双项目综合对比总览

| 对比维度 | 王子周棋洛 `Bilidown`（Electron 桌面端） | `iuroc/bilidown`（Go + VanJS Web 端） | 对 Kilidown 的重构结论 |
| --- | --- | --- | --- |
| **架构与体量** | Electron 13.6.9 / Chrome 91（`Bilidown.exe` + `ffmpeg` + `aria2c`；`app.asar` 大量体积为未裁剪字体）；薄主进程 + 极胖渲染进程 Vue 2 | Go 1.23 单二进制 + `modernc.org/sqlite` + VanJS 静态页 + `ffmpeg`；无独立应用编排层 | 抛弃重型 Electron 与前后端割裂架构；采用轻量 `Python 3.13 + uv` 五层六边形架构 + 分离式短生命单实例 Worker |
| **URL 与入口覆盖** | 覆盖 BV/AV/普通链接/短链/多 P/合集；不支持番剧、课程、UP 主、收藏夹、稍后再看；AV 解析存在误判问题 | 覆盖 BV/多 P/合集/系列/番剧(ep/ss)/收藏夹/UP 主投稿/b23 短链（`subscription/url.go`） | P0 聚焦规范 BV/AV/单 P/HTTPS 短链（严格域/IP 校验）；Phase 1 吸收多形态集合解析思路并补齐稍后再看 |
| **B 站 WBI 与风控** | 无 WBI 签名却调用 `/x/player/wbi/v2`；硬编码旧 UA；缺速率控制与 412/-352 退避 | 有 `wbi.go`，但 `bilibili/client.go:34–67` 每次请求新建客户端导致内存 WBI 缓存失效；高并发前端队列缺共享熔断 | 单进程会话复用连接池 + WBI 持久化 TTL 缓存 + 应用级默认 `direct` 直连 + 共享 412/-352 冷却熔断 |
| **账号登录态管理** | 扫码登录写 `document.cookie` 缺域属性；`localStorage` 明文存信息 | 扫码登录明文存 `SESSDATA` 于 SQLite `field` 表；丢弃 `refresh_token`/`bili_jct`/`buvid` | 统一扫码登录，全量凭据加密存 **Windows DPAPI 当前用户范围私有文件**（**不做 CDP 导入**）；DB/WAL/日志零明文 |
| **下载与混流内核** | `aria2c` JSON-RPC + `ffmpeg`（32 位）；RPC 参数误带 `--` 前缀；混流路径存在 `shell: true` 拼接风险 | `server/task/task.go:338–382` 静态可见 1 KiB 缓冲、此处无 HTTP 状态码校验与 `resp.Body.Close()`；合并后二次全量 `ffmpeg -codec copy` 写元数据 | 采用可插拔能力声明适配器（`yutto` / `yt-dlp`，P1 增 `BBDownNext`）；每项严格单混流者；参数数组化禁 `shell=True` |
| **高画质与音轨** | 支持 8K/HDR/杜比等参数请求；高画质刷新直链存在编码命名不一致缺陷 | 缺 `dash.dolby` 杜比音频解析；纯音频 Hi-Res FLAC 存在错误扩展名命名问题 | P0 必过 4K（2160p）下载与 `ffprobe` 校验；拆分容器与音频编码字段，杜绝错标扩展名 |
| **附属资产能力** | 覆盖封面、XML/ASS 弹幕、CC→SRT 字幕、NFO（XML 存在未转义问题） | 缺字幕、弹幕、封面本地落盘；仅写 `.nfo`（`<thumb>` 仅远链） | 纳入资产流水线并显式区分必需/可选与不可用原因；XML 一律使用标准库安全构造 |
| **批量、去重与续传** | 随机 `vid` 削弱去重；退出清空 `gid` 不利跨会话续传 | 缺全局去重键、缺可靠 `Range` 续传、重启后进行中任务全标 `error` | 身份保留 BV 原大小写载荷 + 三类键分离 + 条件唯一索引 + `staged→validated→publishing→committed` 恢复 |
| **安全与隐私风险** | 解包样本 `background.js` 可见高权限 WebPreferences 设置；`app.*.js` 可见 `support` / `pcCount` 字符串及 `shell` 调用（均需结合触发条件看待，静态存在不代表本次实发遥测） | 默认 `0.0.0.0:8098` 无鉴权监听与任意文件读取/控制接口风险（静态代码路由可见） | 无默认网络监听端口；零第三方遥测；授权根白名单与重解析点校验；DPAPI + 受保护 DACL 临时文件 |
| **订阅与自动化** | 无订阅监控能力 | 含订阅双表 + Cron + `subscription/window.go` 24h 首跑阈值；`runner.go:428` 取列表末项（**仅在来源为倒序时才反取最旧视频**） | Phase 2 吸收 24h 首跑窗口，以联合观察唯一键 `(source_id, platform, item_id, event_version)` 与显式时间排序彻底根治 |

---

## 2. 严重缺陷分级总榜（Kilidown 必须彻底根除的雷区）

### P0 致命级（安全漏洞 / 崩溃 / 数据损坏风险）

| 编号 | 来源项目 | 缺陷描述与静态代码证据 | 风险后果 |
| --- | --- | --- | --- |
| **D-P0-1** | 桌面端 | 解包 `background.js` 可见 `nodeIntegration` / `contextIsolation` / `webSecurity` 等高权限配置，配合未转义 HTML 与无白名单外链调用风险 | 若触发 XSS，可能扩大为本机命令执行风险 |
| **D-P0-2** | 桌面端 | 解包配置中 `aria2c` 监听宽泛地址且存在硬编码 RPC 密钥与关闭证书校验选项 | 同网段或恶意页面可能调用本地 RPC 写文件 |
| **D-P0-3** | 桌面端 | 渲染层存在 `spawn(..., { shell: true })` 拼接路径与文件名调用 `ffmpeg.exe` 的模式 | 标题含特殊字符易引发失败或命令注入 |
| **W-P0-1** | Web 端 | 无鉴权宽泛监听与路径参数读取/删除/退出路由 | 局域网或非授权访问可能读取数据库与文件或终止进程 |
| **W-P0-2** | Web 端 | 全局任务列表缺乏严格锁保护与容量上限 | 并发访问可能引发 Data Race、异常崩溃或内存增长 |
| **W-P0-3** | Web 端 | `server/task/task.go:338–382` 静态可见 1 KiB 缓冲、缺 HTTP 状态码校验与漏关 `resp.Body` | 错误响应页可能落盘，连接句柄可能泄漏 |

### P1 高危级（风控 / 稳定性 / 核心功能缺陷）

| 编号 | 来源项目 | 缺陷描述 |
| --- | --- | --- |
| **D-P1-1** | 桌面端 | 内核停留在老旧 Electron 13.6.9 / Chromium 91；解包样本 `app.8ec346bd.js` / `app.1f770f5f.js` 仍静态可见 `support` 与 `pcCount` 相关字符串（触发条件依赖旧逻辑，本报告不宣称已实测发生外部遥测） |
| **D-P1-2** | 桌面端 | 高画质刷新直链存在编码命名不一致与补拉逻辑缺失；无 WBI 签名直接请求 WBI 接口 |
| **D-P1-3** | 桌面端 | 随机 `vid` 导致去重失效；aria2 RPC 选项带 `--` 前缀；退出清空 `gid` 破坏续传；存在多处状态判断与孤儿进程遗留缺陷 |
| **W-P1-1** | Web 端 | `bilibili/client.go:34–67` 每次请求新建客户端，导致内存 WBI 缓存失效且缺跨请求共享退避与熔断 |
| **W-P1-2** | Web 端 | SQLite 并发配置与事务锁范围不完整；日志写入失败直接终止进程 |
| **W-P1-3** | Web 端 | 1 KiB 缓冲串行下载；合并缺覆盖保护与存在二次全量 `-codec copy` 写元数据双倍 I/O；缺可靠续传与去重 |
| **W-P1-4** | Web 端 | `subscription/runner.go:428` 取末项（在倒序列表场景下会反取最旧条目）；缺 `Content-Length` 时需防除零产生 `NaN`/`Inf` |

---

## 3. 上游生态归档事实核验

| 上游仓库 | 核验归档时间 | 对选型的含义 |
| --- | --- | --- |
| `nilaoda/BBDown` | 2026-05-14 | 原仓库归档停更，不能作为唯一强绑定下载器 |
| `Nemo2011/bilibili-api` | 2026-07-06 | 原仓库归档只读，核心解析不绑定该重库 |
| `SocialSisterYi/bilibili-API-collect` | 2026-01-30 | 文档仓库归档只读，薄协议适配须自维护契约测试 |

> 注：归档仅说明原仓库维护状态，不否定社区活跃分支（如 `BBDownNext`），但在接入任何活跃分支前仍须冻结版本 tag、校验哈希并核实实际帮助输出与能力边界。

---

## 4. 值得 Kilidown 吸收的设计亮点清单

1. **来自 `iuroc/bilidown`（Web 端）**：
   - `subscription/window.go` 的 **24h 首跑防雪崩窗口**思路（Phase 2 落地，配合联合观察键与显式排序修复）；
   - 统一多形态 URL 识别与纯函数式画质/编码回退策略；
   - Emby / Jellyfin 规范化命名思路与敏感配置白名单隔离原则。
2. **来自王子周棋洛 `Bilidown`（桌面端）**：
   - 先预检（`inspect_url` / `dry_run`）再派发的交互心智；
   - 变量化命名与按视频建子目录防铺乱策略（改为 UTF-16 长度预算与重解析点校验）；
   - 完整附属资产闭环（封面 + 弹幕 + 字幕 + 纯文本转录派生 + NFO）；
   - 多源 CDN 容灾与执行前实时获取直链思路（绝不在入队时固化有时效性的 `playurl`）。
