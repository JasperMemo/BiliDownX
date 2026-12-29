# Kilidown 阶段交接与续跑指南（Handoff）

> **更新时间**：2026-12-29 18:06（分支：`JudgeZhao/refactor-bilidown`）  
> **当前里程碑**：**G0 基线门禁 + P0 最小铁桶闭环已交付并通过离线自动化测试（43/43）及真实 B 站扫码登录与端到端 1080P HEVC + 5 项全附属资产线上实测**。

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
3. **待用户抽空补验 1 项**：挑选一个 `inspect` 返回 `available_qualities` 含 `120` 的真 4K 片源，跑一次 `--preset archive_4k` 验收线上 4K（离线 4K 混流与 `ffprobe` 已通过；如遇 21:9 电影宽屏 4K `3840×16xx`，可在 `src/kilidown/adapters/downloaders/__init__.py` 的 `probe()` 中评估是否放宽短边 `2160` 判定）。

---

## 3. 下一阶段续跑清单（新会话 / Codex Worker 接力入口）

请先阅读 [docs/README.md](README.md) 与 [docs/06-implementation-roadmap.md](06-implementation-roadmap.md)，按顺序推进：

### 下一棒 A：P0.5 增强增量（建议先做，低风险高体验）
1. **弹幕与音频增强**：补充 XML → ASS 弹幕转换（支持 `xml`/`ass`/`both`），音频 `audio_podcast` 支持 MP3/FLAC 转码选项（严禁把有损源标称无损），封面可选 `jpg`/`webp` 转换；
2. **自定义预设与模板增强**：支持用户新增/修改自定义预设、复杂日期/序号格式化与跨模板共享侧车复用；
3. **4K 宽屏容忍与体验打磨**：检查 21:9 宽屏 4K（`3840×1600+`）的 `ffprobe` 判定策略，避免误拒合法宽屏 4K 片源；
4. **注意**：用户已明确拍板 **不做浏览器 CDP 一键导入**，请勿重新引入。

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
