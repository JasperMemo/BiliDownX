# Kilidown 阶段交接与续跑指南（Handoff）

> **更新时间**：2026-12-29 18:13（分支：`JudgeZhao/refactor-bilidown`）

> **当前里程碑**　P0.5 指定增强项已完成，离线测试 55/55。P0 基线见 `40cdfdf`。真实扫码与 1080P HEVC 五项归档为上次验收记录，本轮没有使用真实账号。

---

## 1. 已交付并锁定的基线环境

| 项目 | 实测锁定版本 / 路径 |
| --- | --- |
| 工作区 | `D:\Orca workspace\Kilidown\sandtiger` |
| 隔离 Python / SQLite | `Python 3.14.6` + **`SQLite 3.53.1`（WAL）**（彻底规避系统 3.50.4 WAL Reset 缺陷） |
| MCP / Pydantic | 官方 **`mcp 2.4.1`**（`MCPServer`, `Context`）+ `pydantic 2.14.4` |
| 下载内核（隔离于 `.venv`） | `yutto 2.3.1` + `yt-dlp 2026.12.12` |
| 媒体工具 | `C:\ffmpeg\bin\ffmpeg.exe` & `ffprobe.exe`（`9.1-full_build`） |
| 本机数据与输出目录 | 状态/凭据/日志：`C:\Users\Jasper\.kilidown`；默认媒体归档根：`C:\Users\Jasper\Videos\Kilidown` |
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

### 下一棒 B：Phase 1 大规模结构化批量下载
1. **集合展开（`DiscoveryProvider` 批量解析）**：支持多 P 课程（`parts` 范围筛选）、合集（`ugc_season`）、系列（`series`）、收藏夹、UP 主主页、稍后再看的分页限流展开；
2. **Manifest 批量编排**：支持 `kilidown batch submit --manifest <json|yaml|jsonl>` 与 `batch validate`；
3. **高阶画质引擎**：可选接入 `BBDownNext`（NativeAOT）并按策略自动降级 `yt-dlp`。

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
