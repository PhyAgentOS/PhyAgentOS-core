# 版本动态、预览说明与 v1.x 使用指南

[English](releases.md) · [简体中文](releases_zh.md) · [返回 README](../README_zh.md) · [完整更新日志](../CHANGELOG.md)

本页汇总 `v2.0.0` 预览版的定位与当前不足、此前 README 展示的动态与版本亮点，以及继续使用稳定版 `v1.2.0` 的方式。逐条变更明细请以仓库根目录的 [CHANGELOG.md](../CHANGELOG.md) 为准。

## 1. 当前版本：v2.0.0 预览版（`v2.0.0.pre1`）

`v2.0.0.pre1` 是面向新架构的预览版，**不是正式稳定版**，主要用于验证 Agentic Orchestration Layer 与 Physical Execution Layer 解耦后的整体流程和 Skill Hub 生态。当前仓库 `pyproject.toml` 中的包版本仍为 `1.2.0.post4`，后续完善后会统一发版为 `v2.0.0`。

这一版的主要方向变化：
- 剥离旧版聊天通道与总线（`channels/`、`bus/`、`cron/`、`heartbeat/`），重构为 Python Host + 独立 Node.js/TS Core worker（JSONL 通信）+ Model 适配层。
- 强化 Skill Hub 生态定位，覆盖推理与规划、仿真与数采、模型训练与评测、控制与工具使用、真机应用五类方向。
- 增加终端人工确认、任务绑定与中断恢复，并保留 `paos skill` / `paos forge-node` 独立管理物理执行层的能力。

### 当前已知不足

如果你准备用于生产环境、论文复现或依赖旧版功能，请先注意以下限制：

- **非正式版，接口仍会调整**：CLI 参数、配置字段与内部协议在 `v2.0.0` 正式版发布前可能继续演进。
- **RSI 与经验沉淀链路尚未迁入新版**：旧版中的递归自进化闭环、Lesson 晋升与部分 `interaction` 流程还未在新版内置 Agent 上恢复，当前重点放在编排稳定性与物理执行接口。
- **不再内置 IM 通道与定时任务**：聊天渠道（`channels/`）、消息总线（`bus/`）、`cron/` 和 `heartbeat/` 已移除，目前只提供本地终端 CLI / TUI。
- **部分文档仍在同步**：`CONTRIBUTING*.md` 和 `docs/` 下的部分手册仍沿用 `v1.2.0` 命令与术语（例如 `paos onboard`、`paos provider`、`paos skill reconcile`、`TrackB` 等）。
- **审批与本地工具边界**：`paos agent -m` 等非交互模式没有确认入口，安装或启停 Skill、发起 Action/Session 会被直接拒绝。本地编码工具默认开启且不逐条弹窗（调用记录写入本地审计日志）。
- **图像上下文与容错待优化**：纯 VLM 闭环中频繁回看放大图会让未缓存输入 Token 偏高。如果模型自写脚本生成损坏 PNG 并用 `read` 读回对话历史，后续请求可能持续触发 HTTP 400（待补图片可解码性校验）。
- **评测仍是前期结果**：目前 LIBERO-Spatial 仅完成单组 30 集五方案对比，正式版前会补充重复轮次和更多基准。

## 2. 关于 v1.x 系列与使用方式

`v1.2.0`（2026-11-22）是 `v1.x` 系列的最新稳定版本，对应旧版单体架构以及 `paos onboard`、`paos provider`、`paos skill reconcile`、DeepSeek Harness 插件（`@x-era/dsh-forge`）等命令与生态。需要稳定复现或继续使用这些功能时，建议直接安装 `v1.2.0`。

### 方式一：通过 PyPI 安装

```bash
python -m venv .venv
source .venv/bin/activate          # Windows PowerShell: .venv\Scripts\Activate.ps1
python -m pip install "PhyAgentOS-ai==1.2.0"
paos onboard
```

### 方式二：通过 Git tag 拉取源码

```bash
git clone --branch v1.2.0 https://github.com/PhyAgentOS/PhyAgentOS-core.git
cd PhyAgentOS-core
python -m venv .venv
source .venv/bin/activate          # Windows PowerShell: .venv\Scripts\Activate.ps1
python -m pip install -e .
paos onboard
```

安装后可用 `paos provider configure <provider>` 配置模型，再用 `paos status` 和 `paos agent` 启动旧版内置对话。

### 方式三：配合 DeepSeek Harness（DSH）插件使用

使用 Node.js 24.9 或更高版本，在 DSH Web 对话中直接调用 Forge Skill（详见 [PhyAgentOS-DSH-Plugin](https://github.com/PhyAgentOS/PhyAgentOS-DSH-Plugin)）：

```bash
npm install --global @deepseek-ai/dsh@0.2.2-rc.1
dsh plugin --profile web add @x-era/dsh-forge
dsh web
```

### v1.x 升级到 v2.0 时的常见差异

| 项目 | v1.2.0 | v2.0.0 预览版 |
| --- | --- | --- |
| 初始化与模型配置 | `paos onboard`、`paos provider configure/use` | `paos setup`，配置写入 `agentHost.model` |
| 运行依赖 | Python 3.11/3.12 | 跑 `paos agent` 需额外安装 Node.js ≥ 22.19.0（只用 `paos skill` 不需要） |
| 外部网关配置 | 兼容旧字段 | 仅接受新 schema（拒绝顶层 `runtime`、`forge.gatewayUrl` 等旧字段） |
| 状态与任务恢复 | `paos skill reconcile <skill>` | Host 任务绑定、`/pause`、`/cancel` 与 `paos agent -c <id>` |

## 3. 历史动态与版本摘要

完整条目和对比链接见 [CHANGELOG.md](../CHANGELOG.md)。

### 项目动态（News）

- **2026-10 · GOSIM Shenzhen 2026 Spotlight**：PhyAgentOS 入选官方 Spotlight 并在「开源机器人」分论坛进行主题分享，现场演示了规划、执行与验证流程。[查看详情](news/gosim-shenzhen-2026_zh.md)

### 版本亮点速览

- **[v1.2.0](../CHANGELOG.md#v120---2026-11-22)（2026-11-22）**：接入 DeepSeek Harness 插件（`@x-era/dsh-forge` 0.2.0），公开 Registry 提供 RoboTwin 2.0（5 个）、LIBERO（11 个）、CALVIN（2 个）共 18 个策略配置与 RoboDojo π0.5 开发包，新增 `paos skill reconcile` 和分块会话归档，同时发布面向 PyPI 的自动化发版流程。[Benchmark Skill 指南](benchmarks.md#benchmark-skills) · [新手仿真教程](../example/beginner-simulation/README_zh.md) · [与 v1.1.1 对比](https://github.com/PhyAgentOS/PhyAgentOS-core/compare/v1.1.1...v1.2.0)
- **[v1.1.1](../CHANGELOG.md#v111---2026-10-23)（2026-10-23）**：新增 Opper 网关、中英文 TrackB 开发指南、Piper X 二次开发示例和贡献指南，补充工作流文档/Node 改动告警以及派发前拒绝的结构化错误处理。[与 v1.1.0 对比](https://github.com/PhyAgentOS/PhyAgentOS-core/compare/v1.1.0...v1.1.1)
- **[v1.1.0](../CHANGELOG.md#v110---2026-10-09)（2026-10-09）**：集中管理模型 provider 并接入 OpenAI Responses API，新增 `directory_tar_gz` Forge Node 打包格式、可选 `interaction` 基础链路与更严格的 Dora 状态解析。[与 v1.0.0 对比](https://github.com/PhyAgentOS/PhyAgentOS-core/compare/v1.0.0...v1.1.0)
- **[v1.0.0](../CHANGELOG.md#v100---2026-08-30)（2026-08-30）**：首个稳定版，升级 `@whiskeysockets/baileys` 至 `7.0.0-rc14` 修复 `CVE-2026-48063`。
