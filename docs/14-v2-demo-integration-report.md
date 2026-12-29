# V2 Demo 试合并与回归

本地分支 `integration/v2-demo` 从 `integration/w1-trial-merge@e1a67db` 起步。8 次 `--no-ff` 合并均无冲突，最终受测提交为 `279404ebcf9fc1e79489cf26d534ebe7a12ab797`。报告单独提交。

| 顺序 | 来源分支 | 末梢 SHA | 合并 SHA |
| --- | --- | --- | --- |
| 1 | JudgeZhao/v1-blueprint | eadcbdd | 214f3d6 |
| 2 | v1/m-format-regression | 44a6a38 | b919cc2 |
| 3 | v1/desktop-sidecar | 3583cd2 | 44f0bd6 |
| 4 | v1/u2-job-status-retry | 89a66cb | 84a053c |
| 5 | v1/u1-path-preview | dbbbc4c | f4b72df |
| 6 | v1/d1-basket-store | efbe5aa | a72bb70 |
| 7 | v1/e1-explore-pages | b066754 | 9a83b86 |
| 8 | v1/asset-state | 4895821 | 279404e |

## Windows x64 本地门禁

使用 CPython 3.14.6，临时目录、缓存和应用状态定向到 D 盘工作树的 `.kilidown-tmp`。未做系统级写入追踪。

| 检查 | 实测结果 | 退出码 |
| --- | --- | --- |
| `uv lock --check` | 解析 67 个包 | 0 |
| `uv sync --locked --python 3.14.6` | 安装 64 个包 | 0 |
| Ruff check / format --check | 0 条问题，83 个文件格式合规 | 0 / 0 |
| web 逐文件 `node --check` | 10 个 JS、3 个 MJS 全部通过 | 各 0 |
| `pytest --noconftest -q tests/test_packaging_config.py` | 10 通过，0.79 秒，已计入全量 | 0 |
| `pytest -q -ra` | 260 通过，0 失败，0 跳过，88.02 秒 | 0 |
| `desktop/probe_host.py --smoke` | 2 轮通过，覆盖健康检查、鉴权、CSRF、预演、停止、重启与 EOF，两次均释放端口 | 0 |
| `scripts/packaging/plan.py --all --dry-run` | 3 个目标各列 4 个计划文件，Windows 缺 6 项，两种 macOS 各缺 7 项 | 0 |
| `git diff --check e1a67db...HEAD` | 受测差异 47 个文件，0 条空白错误 | 0 |
| `git grep -inE` 静态扫描 | 61 个受检文件，5 类红线均 0 命中 | 1（无匹配） |

扫描覆盖 `.github`、`desktop`、`scripts`、`src`、`web` 和 `pyproject.toml` 中的受控文件，排除 Markdown。检查 `shell=True`、`0.0.0.0`、CDP 导入与调试入口、Linux/Ubuntu 构建、Phase 2 表名 `discovery_sources` 与 `seen_items`。另查测试目录的 4 处匹配，均为反例或禁止性断言。

## 能力与验收边界

**已验证**　自动化回归覆盖媒体工具选择与拒绝路径、合成混流与失败保护、路径预览和过期响应、失败阶段与重试确认、暂存篮持久化及中断恢复、按需分页与去重、资产状态判定。桌面链路验证到 Python 探针与 Sidecar。

**待验**　Windows x64 安装包、宿主集成和 Authenticode 签名，macOS arm64 与 macOS x64 安装包、运行时、Developer ID 签名与公证，三端媒体工具及冻结器与 hooks 锁定、Rust 宿主和原生冒烟均待验。真实剪辑软件导入与动态 HDR 待验。

## 未接线清单

| 工单 | 后续工作 |
| --- | --- |
| U3 | 将资产和诊断结果接入库核验视图，支持重查 |
| F1 / F2 | 重定位与指纹确认，按缺项仅补附件 |
| D2 / D3 | 暂存篮预览、冲突检查、冻结快照与幂等入队 |
| T1 / T2 | 逐轨证据、选择约束和引擎执行校验 |
| J1 / J2 | 浏览、暂存、定位、补件的 API 与桌面桥接，前端动作联调 |
| S1 | Tauri 真窗、四视图、断线恢复和退出验证 |
