# V2 RC 验收报告 · 内部源码候选

2026-12-30，Windows x64。受验分支 `integration/v2-rc` 的最终源码提交为 `ad544b7660e61bcc0f3a9a4f779a920b8060f599`。报告单独提交，可用 `git log -1 --format=%H -- docs/16-v2-rc-release-readiness-report.md` 查询报告提交。

## 集成范围

| 里程碑 | 合入模块与提交 |
| --- | --- |
| W1 至 V2 demo（`e1a67db` → `8068932`） | 路线图与二期审计、CI 矩阵、R0 工具解析及发行许可、桌面 sidecar、格式转换与校验、UX 信息澄清、U1 路径预览、U2 状态与重试、U4 失败阶段、单视频探索与 E1 分页、暂存篮模型与 D1 持久化、归档资产状态 |
| demo R2（`8717248`） | F1 同根重定位、U3 归档核验、D2 预览及冲突检测、D3 幂等提交、T1 音视频轨道选择 |
| demo R3（`d486385`） | F2 附件修复、T2 轨道约束、M1–M5 卷与路径、存储、进程、凭据和核心跨平台适配、R1 后端角色及冻结布局、S1 Tauri 宿主与 UI 收集、sidecar 白名单修正 |
| J1 / J2（`d36bc0c` → `b4ee9f4`） | Web 与桌面 API、探索历史、暂存篮、轨道核验、重定位与修复、冷却提示、控制台与演示接线及契约测试 |
| RC | 性能基线 `0adea3b` 与优化 `33305f9` 经 `c56cedf` 合入，R2 打包、冒烟和签名阻断脚本 `1bae247` 经 `1ff0b04` 合入。`b0c5664` 隔离装配测试目录。最终合并 `ad544b7` 纳入实际预设展示与过期预览失效 `da266ea`、多来源清空确认与中断恢复 `9d367bd`。三次 RC 合并均无冲突。 |

## 本机实跑

临时目录、应用数据、uv 缓存、Python 和虚拟环境均定向到工作树的 `.kilidown-tmp/`。根目录 `.venv` 联接到其中的虚拟环境，供性能脚本统计依赖体积。下表 Python、Ruff 和 pytest 命令均经 `uv run --locked` 执行。

| 门禁 | 结果 | 退出码 |
| --- | --- | --- |
| `uv lock --check` / `uv sync --locked --python 3.14.6` | 解析 67 包，同步检查 64 包 | 0 / 0 |
| `ruff check .` / `ruff format --check .` | 检查通过，124 个文件格式合规 | 0 / 0 |
| `web/` 下 JS、MJS 逐文件 `node --check` | 19/19 | 各 0 |
| `pytest --noconftest -q` | packaging_config、M1–M5、r1_roles、r2_packaging 共 8 个测试文件，105 passed，9.86 秒 | 0 |
| `pytest -q -ra` | 491 passed，119.90 秒 | 0 |
| `python desktop/probe_host.py --smoke` | 7556 健康、鉴权、CSRF、dry_run、停止，7605 重启、EOF，两端口均释放 | 0 |
| `python scripts/packaging/assemble.py --target windows-x64 --dry-run` / `python scripts/packaging/plan.py --all --dry-run` | Windows 装配预演及三目标计划输出成功，均列出缺件 | 0 / 0 |
| `create_app` + Uvicorn 真实 HTTP | 14 次请求及端口释放检查通过，详见下文 | 0 |
| `rg -ni` 扫描 src、web、desktop、scripts，排除 `*.test.mjs` 和 `*.lock` | `shell=True`、`0.0.0.0`、CDP、Chrome DevTools Protocol、`discovery_sources`、`seen_items` 均零匹配 | 1（无匹配） |
| `git diff --check e1a67db...HEAD` | 无空白错误 | 0 |

在 `127.0.0.1:7848`，首页和 `GET /api/bootstrap` 均为 200。`/static/features/` 下 basket、explore、relocate、repair、tracks 五个生产模块均为 200，MIME 均为 `text/javascript`，响应字节与源文件一致。无令牌 POST explore 返回 403（CSRF）。GET explore、tracks/plan 均为 405。GET basket、settings 均为 200，携带有效令牌 POST 两者均为 405。服务退出后连接被拒绝（10061），同地址同端口重新绑定成功并关闭。

## 性能对照

引用 [性能报告的优化前后实测对比](15-performance-baseline-and-optimizations.md#优化前后实测对比)。同机同环境各三轮，`doctor()` 中 ffmpeg、ffprobe 各从 9 次启动降至 2 次，合计 18 → 4 次。冷跑中位数 3968.447 → 2888.309 ms（降低 27.2%），暖跑 3915.729 → 2935.163 ms（降低 25.0%）。这组数据来自开发态专项复测，发行包哈希耗时待测。

## 使用边界与发布待验项

- 手选轨道仅供核验，未绑定下载预设。实际下载按生效预设执行，精确帧率与 HDR 均无保证。
- 多来源清空逐来源执行，操作非原子。中断后可恢复已确认移除项，撤销仅限当前页。设置接口只读，GET 200、POST 405。
- Windows x64、macOS arm64 和 macOS x64 安装分发产物、媒体工具锁与哈希、冻结工具及 hooks 锁均 pending。Rust 编译、真窗运行、Windows 宿主集成、签名与 macOS 公证、三平台干净机安装、启动和退出均待验。
- 两种架构的 macOS 原生 runner 仍需完成全量收集、pytest、doctor 和冒烟。`.github/workflows/ci.yml` 中 `native-ready` 保持 `exit 1`，此处为配置核对。
- 真实剪辑软件兼容性、动态 HDR 和系统级 ProcMon 写入追踪待验。当前重定向仅说明进程环境配置，系统盘写入情况仍需实测。
