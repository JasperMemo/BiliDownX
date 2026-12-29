# Kilidown W1 四线试合并验证

2026-12-29 · Windows · 本地分支 `integration/w1-trial-merge`

## 合并与资源保护

以 `JudgeZhao/refactor-bilidown` 的 `f584fc2` 为起点，按表中顺序执行 `--no-ff`。三次合并均无冲突，四条源分支复核均指向指定提交。联调未发现需要修改代码的缺陷。

| 合入分支 | 源提交 | 合并提交 |
| --- | --- | --- |
| JudgeZhao/frontend-ui | 5531a91 | 3fbe68b |
| JudgeZhao/research-packaging | 571dd11 | 9c3eae2 |
| JudgeZhao/research-legacy-audit | 1c19567 | 8a68a83 |

合并前逐文件计算 SHA-256，将整个未跟踪的 `assets/` 移至工作树内 `.kilidown-tmp/untracked-assets-backup/`，复核 9 个文件。下表列出差异项的哈希前 12 位，前端侧取 Git blob 原始字节。五个文本文件将本地 CRLF 转成 LF 后均逐字节相同。`brand/favicon.ico`、`brand/icon.png`、`brand/preview.png` 原始字节相同。`untitled.sessiondash` 保留原位且未跟踪。

| assets 下的相对路径 | 本地备份 | 5531a91 |
| --- | --- | --- |
| brand/README.md | 9141d5b1bea8 | ed2719d3060d |
| brand/brand.css | a337fb42ad22 | 0259a105ec64 |
| brand/icon.svg | 6169d2685253 | 527c32a18303 |
| brand/kilidown-dark.svg | 16ee442a895e | f8fbdce9203c |
| brand/kilidown.svg | 7a520b38b95f | c08b32d57bd3 |
| Kilidown-Brand-v3.zip | 91425ed5fb92 | 仅本地存在 |

## 自动化与静态检查

- 全量 pytest 129 项通过，耗时 35.10 秒，含 `tests/test_web_ui.py` 的 16 项。Ruff 检查通过，56 个文件格式合规。uv 离线锁检查解析 67 个包。Node v24.18.0 逐个检查 9 个 JS 文件，全部通过。
- 全仓扫描并复核命中位置。运行代码和前端资产中未发现 `shell=True`、`0.0.0.0` 监听、CDP 导入、Phase 2 订阅模块、依赖 chmod 保护 Windows 凭据的声明或外部 CDN 引用。文档含历史审计、约束与未来规划，测试含拒绝用例。
- D 盘路径核验覆盖 TEMP、TMP、Python 字节码、pytest 临时目录、uv 缓存、服务 home、归档根和 Chrome 独立配置目录。未采集系统级文件写入跟踪，无法证明进程树对 C 盘零写入。
- 合并后 docs 内 26 处 Markdown 本地链接的文件目标均存在。`docs/README.md` 导航止于 06，缺少 07、08、09 和本报告的入口。

## 真实回环联调

在 `.kilidown-tmp/e2e-runtime/` 下使用全新 home 和空归档根，运行 `kilidown web serve --host 127.0.0.1 --port 18765`。仅在该服务进程内替换扫码上游响应和 Worker 启动函数，避免真实登录与下载。HTTP、SQLite、预设持久化和 SSE 走真实实现。

| 验证项 | 结果 |
| --- | --- |
| 首页、9 个 JS、控制台 CSS、插图、7 个品牌文件 | 19 个 GET 全部 200，响应体与磁盘逐字节相同 |
| bootstrap、health、CSRF、扫码启动 | 两个 GET 200，缺令牌 POST jobs 返回 403。带令牌扫码启动 200，校验会话别名、SVG 和 PNG 数据 URI |
| batch/validate 与 jobs | JSON、YAML、JSONL 使用 format/content 各受理 2 条。dry_run 返回成功，任务列表仍为空 |
| library、presets、settings | offset=2 且 limit=1 返回空页。预设 POST、PUT 及回读均 200，确认引擎变更。设置 GET 200、PUT 405 |
| 任务事件 | 另建隔离任务并取消，events 返回 200 和 text/event-stream，首事件 job.snapshot 含对应任务 ID |
| Chrome 无头浏览器 | 点击任务列表、媒体库、预设与设置、视频解析，逐次核对可见视图。深浅主题切换后背景色随之变化。23 个响应，0 个 HTTP 错误、0 个 JS 异常或控制台错误 |
| 清理 | 退出测试浏览器，终止 CLI 服务进程树，复查 18765 无监听且连接失败 |

## 白天待验与决策

- 用授权账号实测扫码、登录态与退出，验证真实解析、严格 4K 下载、混流归档、媒体库巡检及 Worker 中断恢复。补采进程树文件写入记录以验收零越界写入。
- 依据 08 决定首发入口、Windows x64 和媒体工具分发、非 C 盘 NTFS 与跨机登录边界、签名预算及发布责任人。依据 09 确认首发交互改进范围与后续排期。
