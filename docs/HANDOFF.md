# Kilidown 阶段交接与续跑指南（Handoff）

> **更新时间**：2026-12-29 18:21（分支：`JudgeZhao/refactor-bilidown`）

> **当前里程碑**　P0.5 指定增强项已在 `5552d0d` 交付。Phase 1 集合与 Manifest 首个增量已完成离线验收，共 75 项测试通过。P0 基线见 `40cdfdf`。真实扫码与 1080P HEVC 五项归档为上次验收记录，本轮没有使用真实账号。

---

## 1. 已交付并锁定的基线环境

| 项目 | 实测锁定版本 / 路径 |
| --- | --- |
| 工作区 | `D:\Orca workspace\Kilidown\sandtiger` |
| 隔离 Python / SQLite | `Python 3.14.6` + **`SQLite 3.53.1`（WAL）**（彻底规避系统 3.50.4 WAL Reset 缺陷） |
| MCP / Pydantic | 官方 **`mcp 2.4.1`**（`MCPServer`, `Context`）+ `pydantic 2.14.4` |
| 下载内核（隔离于 `.venv`） | `yutto 2.3.1` + `yt-dlp 2026.12.12` |
| 媒体工具 | `C:\ffmpeg\bin\ffmpeg.exe` & `ffprobe.exe`（`9.1-full_build`） |
| 本机数据与输出目录 | 工作区根下的 `.kilidown/` 存状态和凭据，`.kilidown-output/` 存媒体，`.kilidown-tmp/pytest/` 存测试数据。显式 `KILIDOWN_HOME` 和本地 `config.toml` 的 `[roots]` 优先。旧用户目录账本与凭据不会自动迁入。 |
| 参考历史源码（工作区外） | `D:\Bilidown_src`（`iuroc-bilidown`、`bilidown-reborn`、`bilidown-web` 及两版 `app.asar` 解包） |

---

## 2. 已通过的验收记录

1. **自动化门禁测试**：`uv run pytest -q` → **43 passed**（覆盖 DPAPI + Windows DACL 凭据安全、原大小写 BVID 与三类去重、两步离线受理、`LockFileEx` + `lease_epoch`、可恢复发布、双引擎 4K HEVC `3840×2160` 离线混流、回环 Range 续传、真实 `stdio` MCP v2 两代握手、CLI JSON 与 412/-352 共享冷却）。
2. **线上真实端到端验证（测试账号 2）**：
   * 修复 `account.bilibili.com` 扫码白名单后，`uv run kilidown auth login --qr` 终端扫码登录成功，凭据加密落盘 DPAPI；
   * 实测 `uv run kilidown get BV1Q827zBE42 --preset archive_1080p --engine yutto --danmaku --watch --jsonl` 完整落盘 5 项校验资产：`media.mp4`（`1920×1080` HEVC+AAC）、`poster.jpg`、`danmaku.xml`、`metadata.json`、`media.nfo`，且非法字符 `|` 自动清洗、原大小写 BV 完整保留。
3. **待用户抽空补验 1 项**：挑选一个 `inspect` 返回 `available_qualities` 含 `120` 的真 4K 片源，跑一次 `--preset archive_4k` 验收线上 4K。离线 4K 混流与宽屏校验见下一节。

---

## 3. 下一阶段续跑清单（新会话 / Codex Worker 接力入口）

请先阅读 [docs/README.md](README.md) 与 [docs/06-implementation-roadmap.md](06-implementation-roadmap.md)，按顺序推进：

### P0.5 已交付并验证

- `uv run pytest` 共 55 项通过（24.99 秒），`uv run ruff check src tests`、`uv run ruff format --check src tests`、`uv lock --check` 均通过。已实跑 FFmpeg 的 AAC→MP3/FLAC、Pillow 的 JPG/WebP、biliass 的 XML→ASS、宽屏 FFprobe 和本机 CLI/MCP 参数。网络和真实账号未参与本轮测试。
- `--danmaku` 仍为 XML，可选 `none/xml/ass/both`，同一份 XML 仅请求一次。未能取得弹幕时记录分格式警告。封面用 `--cover jpg|webp|none`。追加格式优先使用通过哈希校验的同目录 XML 或已有封面。不同模板渲染到同一媒体、同一基础预设、同一目录时共享已有归档。目录不同则分别归档。
- `audio_podcast` 默认保留 M4A/AAC。选 `--audio-format mp3|flac` 即显式选择转码，可加 `--audio-policy transcode`，不兼容的 copy 会被拒绝。优先用已归档 M4A 转码。FLAC 来源为有损 AAC，输出标签、探测记录与转换警告均标明来源，不代表恢复无损音源。
- 4K 仍须具备可播放的 120 档，成品要求长边至少 3840、短边至少 1600。实测 3840×1600、3840×1650、3840×2160 通过，1920×1080、2560×1600、3840×1080 拒绝。
- 本地自定义预设保存在 `KILIDOWN_HOME/presets.json`。用 `presets create|update|save` 编辑，内置预设只读，任务受理后配置冻结。指定 `--base` 会重置该预设的原设置。日期只接受 `%Y %y %m %d` 与安全分隔符，序号宽度最多 6。实际编码或高度变量在探测后渲染。MCP 维持 8 个工具、5 个资源入口和 2 个提示，允许传自定义 preset、assets 和 format，无预设写权限。
- 本轮未实现 CDP、自动刷新、外部 Cookie 导入或通用跨目录整理。在线 4K 仍待有权限的片源核验。所有脚本在工作区根目录运行。

```powershell
uv run kilidown presets create wide --base archive_4k --danmaku both --cover webp --naming-template '{pubdate:%Y-%m}/{p_index:03d}_{title}' --json
uv run kilidown presets update wide --cover jpg --json
uv run kilidown get BV1Q827zBE42 --preset audio_podcast --audio-format flac --audio-policy transcode --dry-run --json
```

### Phase 1 首个增量已交付

- `uv run pytest` 通过 75 项（30.40 秒）。`uv run ruff check src tests`、`uv run ruff format --check src tests`、`uv lock --check` 全部通过。新增 20 项离线测试覆盖集合分页、过滤、Manifest 校验、MCP 参数、原子展开、1,000 项边界、暂停、取消、风控、课程多 P 到字幕归档。数据来自合成响应，尚未实测线上各集合。
- 旧入口默认保持 1–10 个独立视频。集合 URL 自动启用结构化模式。多 P 指定 `--parts all` 或 `--parts 1,3-5`。视频附带的合集指定 `--expand ugc_season`。使用 `--expand auto` 可显式启用结构化输入。支持 UP 主页、收藏夹、空间列表 season/series、稍后再看，日期按北京时间比较，关键词按标题匹配。稍后再看需已登录。已声明多 P 数量的列表条目按分 P 展开。未声明且实际多 P 的条目保留单 P 防误选检查，请单独指定范围。
- 入口离线写入一个待展开意图。Worker 在共享限速与冷却下逐页获取，只在整轮成功后原子替换为有序下载项。暂停后恢复会重新开始尚未提交的枚举。分页重复、单源超过 100 页、实际展开超过上限均明确失败，不静默截断。每个已展开条目沿用原下载与发布流程。可按 `jobs status JOB_ID --detail items --limit 20 --cursor 0 --json` 查看详情。
- `batch validate` 和结构化 `--dry-run` 只做本地静态校验，不访问 B 站或承诺远程条数。Manifest 是用户明确指定的本机文件，最多 2 MiB、500 个输入，展开最多 1,000 项。支持 JSON/YAML 对象或数组、JSONL 每行一个条目。禁止重复键、YAML 锚点、别名和不可信标签。优先级依次为命令行覆盖、单条覆盖、文件 defaults、本机预设。文件不存入账本，只冻结已校验配置和规范来源。MCP 不接受本地 Manifest 路径，保持 8 个工具与 5 个资源入口，并增加第 3 个提示 `batch_course_download`。
- 代码入口为 `core/batch.py`、`adapters/bilibili/collections.py`、`Store.expand`、`Worker.execute`，测试集中在 `tests/test_batch.py`。仍使用现有 WAL 库，原受理和归档记录无需迁移。当前按单 Worker 串行下载，尚未接入可选 BBDownNext、自动引擎切换、订阅或常驻服务。

以下是本地 course.yaml 的格式示例。示例仅用于静态校验，提交前应改用有权访问的真实课程和分 P 范围。

```yaml
defaults:
  preset: archive_1080p
  assets:
    cover: webp
    danmaku: both
max_items: 20
items:
  - input: BV1xx411c7mD
    parts: "1,3-5"
```

```powershell
uv run kilidown batch validate --manifest .\course.yaml --json
uv run kilidown batch submit --manifest .\course.yaml --dry-run --json
uv run kilidown batch submit --manifest .\course.yaml --watch --jsonl
```

### 下一步验证

优先在真实有权限账号环境低频抽查 4K 宽屏、单个多 P 课程与一页集合。核对返回字段、总量和实际画质后再做大批次。不要用真实网站制造限流。BBDownNext 的认证隔离、版本固定、混流和断点能力须单独验证。

### 下一棒 C：Phase 2 自动更新监控闭环（延后）
* 按 [docs/05-monitoring-and-scrapling-comparison.md](05-monitoring-and-scrapling-comparison.md) 落地 `BiliApiSource` + `discovery_sources` / `seen_items`（联合主键防跨源误去重）+ 首跑 24h 防雪崩 + Windows 定时任务 + 可选 `D:\scrapling` / RSS / JsonDrop 插件。

---

## 4. MCP 客户端接入命令（即插即用）

```json
{
  "mcpServers": {
    "kilidown": {
      "command": "uv",
      "args": [
        "--directory",
        "D:\\Orca workspace\\Kilidown\\sandtiger",
        "run",
        "kilidown",
        "mcp",
        "serve"
      ]
    }
  }
}
```
