# Kilidown 权威规格与工程蓝图文档包

> **修订基线（2026-12-29）**：本规格包已根据 GPT-6.3 Ultra 独立审计报告完成全量修订，闭环全部 10 项 P0 阻断缺陷、12 项 P1 重要隐患与 4 项 P2 优化建议，并落地最新产品拍板（**移除浏览器 CDP 导入**、**P0 必含 4K 视频下载**、**P0 最小铁桶闭环 → P0.5 增强增量两步拆分**）。
>
> 参考旧源与只读解包样本独立保存在工作区之外的 `D:\Bilidown_src`（含 `iuroc-bilidown`、`bilidown-reborn`、`bilidown-web` 及只读解包目录），工作区保持纯净。

---

## 文档导航与唯一职责边界

每份文档承担唯一真源职责，避免多头定义引发契约漂移：

| 序号 | 文档 | 唯一职责（Single Source of Truth） | 建议阅读对象 |
| :---: | --- | --- | --- |
| **00** | [00-pm-roadmap-features-and-api.md](00-pm-roadmap-features-and-api.md) | **产品范围与交付价值**：P0 / P0.5 / Phase 1 / Phase 2 / V3 分期路线图、**唯一分阶段可发现能力清单引用**、典型交互原型流、功能矩阵与接口概览 | PM / 全员对齐 |
| **01** | [01-legacy-audit-report.md](01-legacy-audit-report.md) | **旧项目审计依据**：双源旧项目（桌面端 Electron / Web 端 Go+VanJS）源码审计证据、缺陷分级与可吸收设计亮点（已标注证据强度边界） | PM / 架构师 |
| **02** | [02-tech-stack-and-engine-adr.md](02-tech-stack-and-engine-adr.md) | **技术决策依据（ADR-001~004）**：运行时与 SQLite 安全版本门禁、可插拔下载引擎真实边界、分离式 Worker 与 Windows Job 限制、PM 影响总表 | PM / 架构师 |
| **03** | [03-system-architecture.md](03-system-architecture.md) | **系统状态、事务与数据表**：五层六边形强解耦（L1 零第三方依赖）、6 大 Port 契约与引擎能力声明、两步受理模型、锁/租约/`lease_epoch`、发布状态机、SQLite 表与迁移、风控熔断 | 架构师 / 编码工程师 |
| **04** | [04-mcp-and-cli-spec.md](04-mcp-and-cli-spec.md) | **Wire 协议与 CLI 契约**：官方 `mcp` v2 `MCPServer` + `pydantic>=2.12`、分阶段注册清单、完整 DTO 与 Schema 约束、Resources/Prompts、CLI `--json`/`--jsonl` 与统一错误码/退出码 | 编码工程师 / 集成方 |
| **05** | [05-monitoring-and-scrapling-comparison.md](05-monitoring-and-scrapling-comparison.md) | **未来发现与监控规范（Phase 2）**：本机 `D:\scrapling` 只读审查、四大方案对比、`DiscoverySource` 插件契约、防跨源误去重规则与 2a/2b/2c 接入路线 | PM / Phase 2 实施者 |
| **06** | [06-implementation-roadmap.md](06-implementation-roadmap.md) | **执行计划与放行门禁**：环境初始化命令、P0 / P0.5 / Phase 1 / Phase 2 / V3 任务卡、**G0–G4 放行门禁**、**最小反例回归矩阵 T01–T12** 与历史雷区 Checklist | **施工与验收入口** |

---

## 权威核心决策速览

1. **登录策略**：彻底移除浏览器 CDP 一键导入（P0 与 P0.5 均不做），统一以本地安全扫码登录为主；凭据统一使用 **Windows DPAPI 当前用户范围加密私有文件**存储，绝不明文落库。
2. **P0 清晰度红线**：内置预设为 `archive_4k`、`archive_1080p`（默认）、`ai_transcript`、`audio_podcast`；**P0 最小铁桶闭环必须支持并实测通过 4K（2160p）视频下载**（8K/HDR/杜比视界/杜比全景声留待 Phase 1 `BBDownNext` 接入并验证后开放）。
3. **两步交付**：先完成 **P0（最小铁桶闭环）** 通过 G0–G4 与 T01–T11 验收，再增量落地 **P0.5（增强增量）**，严禁在未完成 P0 安全与恢复门禁前堆叠增强功能或提前写入 Phase 2 监控表。
4. **SDK 与运行库硬门槛**：使用官方 `mcp` v2（`from mcp.server.mcpserver import MCPServer, Context`）与 `pydantic>=2.12`；**明确拦截 SQLite `3.50.4` 及 `3.51.0–3.51.2`**，强制绑定已修补运行库（`>= 3.50.7` 且非 `3.51.0–3.51.2`，推荐 `>= 3.51.3`）。

---

## 变更同步校验规则

每次修改规格包必须交叉核对以下一致性：
- 工具/资源/命令/阶段归属以 `04` §1.2「唯一分阶段可发现能力与注册清单」为准；
- 表结构、状态机、事务、键设计与发布协议以 `03` 为准；
- 错误码与 CLI 退出码以 `04` §5 统一字典为准；
- 验收放行条件与反例编号以 `06` §2–§3 为准。

## 下一模型接力施工顺序

1. 先通读 `00`、`02`、`03`，确认当前阶段边界、安全运行库要求与状态机不变量；
2. 严格从 `06` 的 **§0 环境初始化** 与 **G0 版本和阶段门禁** 起步，按 **P0 最小铁桶闭环** 分层施工（禁止提前建 Phase 2 监控表）；
3. 编写 MCP / CLI 时严格遵守 `04` 的 DTO、错误码、阶段注册门禁与 `stdout` 纯净守卫；
4. 所有变更提交前逐条核对 `06` 的 **G0–G4 放行门禁**、**T01–T12 反例集** 与防回归 Checklist。
