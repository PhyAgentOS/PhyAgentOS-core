<div align="center">
  <img src="docs/imgs/logo_en.png" alt="PhyAgentOS" width="460">
  <h3>面向具身智能体的递归自进化系统</h3>
  <p>
    <a href="https://arxiv.org/abs/2607.16636">技术报告</a> ·
    <a href="https://phy-agent-os.net/">官网</a> ·
    <a href="https://paos-platform-web.dev.x-era.com/#/catalog">Skill Hub</a> ·
    <a href="docs/README_zh.md">文档</a> ·
    <a href="https://discord.gg/YJztZ4wUM">Discord</a>
  </p>
  <p>
    <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-4264ce" alt="MIT License"></a>
    <img src="https://img.shields.io/badge/Python-3.11%2B-4264ce?logo=python&amp;logoColor=white" alt="Python 3.11 or newer">
    <img src="https://img.shields.io/badge/Node.js-22.19%2B-4264ce?logo=node.js&amp;logoColor=white" alt="Node.js 22.19 or newer">
    <a href="CHANGELOG.md"><img src="https://img.shields.io/badge/Release-v2.0.0.pre1-4264ce" alt="Release v2.0.0.pre1"></a>
    <a href="https://github.com/PhyAgentOS/PhyAgentOS-core/stargazers"><img src="https://img.shields.io/github/stars/PhyAgentOS/PhyAgentOS-core?style=flat&amp;color=4264ce" alt="GitHub stars"></a>
  </p>
  <p><a href="README.md">English</a> · <a href="README_zh.md">简体中文</a></p>
  <p>
    <a href="#what">简介</a> ·
    <a href="#skill-hub">Skill Hub</a> ·
    <a href="#architecture">架构</a> ·
    <a href="#quick-start">安装</a> ·
    <a href="#agent-usage">内置 Agent</a> ·
    <a href="#skill-usage">Skill 与 Node</a> ·
    <a href="#quickstart-examples">示例</a> ·
    <a href="#documentation">文档</a>
  </p>
</div>

---

<a id="what"></a>
## 1. 简介

PhyAgentOS 把具身智能系统分成智能体编排层（Agentic Orchestration Layer）和物理执行层（Physical Execution Layer）。上层负责理解指令、规划任务和调用工具，下层负责管理技能、运行仿真和驱动机器人。本仓库提供内置 Agent、命令行工具和技能运行管理能力。

🔥**当前为 `v2.0.0.pre` 预览版，近期会继续完善并发布 `v2.0.0` 正式版。** 在无需 RSI 或任务调优的前提下即可用纯 VLM 直接驱动物理执行层，在同等零调优的 LIBERO-Spatial 横向对比中，相比旧版与其他插件宿主成功率高出 13–20 个百分点，执行步数更短。当前预览版的已知不足、历史动态以及 `v1.2.0` 稳定版的使用方式见[版本动态与 v1.x 说明](docs/releases_zh.md)和[更新日志](CHANGELOG.md)。

> 具体的机器人 Skill、Node、模型权重和仿真资产单独分发，可以在 [Skill Hub](https://paos-platform-web.dev.x-era.com/#/catalog) 浏览和获取。

<a id="skill-hub"></a>
## 2. 技能库（Skill Hub）

在 PhyAgentOS 里，Skill 就像 OS 上的应用，可以独立构建、按需组合，也能持续迭代更新。我们在 [Skill Hub](https://paos-platform-web.dev.x-era.com/#/catalog) 里持续沉淀这套技能生态，涵盖推理与规划、仿真与数采、模型训练与评测、控制与工具使用（如 RUA、ReKep、VLA、VWA、混合范式以及 MPC/PID 等经典控制）和真机应用。真机运行积累的反馈也会反过来完善仿真环境，推动虚实迁移。

![Skill Hub 工作流示意图](docs/imgs/skill-hub-flow_zh.svg)

通过命令行可以直接检索并安装 Skill Hub 上已发布的技能，例如常用的仿真评测环境：

```bash
# 在 Skill Hub 中检索技能
paos skill search libero

# 按版本安装公开的仿真评测 Skill
paos skill install libero --version 0.3.9-ubuntu20.1
paos skill install robotwin-benchmark --version 0.3.1
paos skill install calvin-benchmark --version 0.2.4
```

<a id="architecture"></a>
## 3. 架构

![PhyAgentOS 架构图](docs/imgs/architecture_zh.svg)

| 模块 | 所属层 | 职责 |
| --- | --- | --- |
| `PhyAgentOS/agent_host` | Agentic Orchestration Layer | 会话绑定、工具策略、人工确认、Skill/Forge 桥接、`image` 工具与任务记录 |
| `PhyAgentOS/agent_core` | Agentic Orchestration Layer | Node.js/TS worker，处理 JSONL 通信、会话与压缩、重试及 `~/.PhyAgentOS/agent/` 扩展加载 |
| `PhyAgentOS/agent_model` | Agentic Orchestration Layer | 模型配置与多 provider 协议适配 |
| `PhyAgentOS/forge` | Physical Execution Layer | 异步 `ForgeToolClient` 与绑定任务的 Query / Action / Session 接口 |
| `PhyAgentOS/skill_runtime` | Physical Execution Layer | Manifest 解析、归档校验、Registry 缓存、Skill/Node 安装与 Dora 生命周期管理 |
| `PhyAgentOS/cli` · `interfaces/tui` | CLI 与交互 | `paos agent`、`paos setup`、`paos skill`、`paos forge-node` 命令与终端界面 |

<a id="quick-start"></a>
## 4. 安装与配置

### 4.1 环境要求

- Python 3.11 或 3.12、Git
- Node.js ≥ 22.19.0（已验证 Node 24）。运行 `paos agent` 需要 `node`，源码构建需要 `npm`。只使用 `paos skill` 或 `paos forge-node` 时可不安装 Node.js
- Dora CLI v0.4.1（`dora-message` v0.7.0），仅在执行 `paos skill start` 启动托管 profile 时需要

### 4.2 源码安装

```bash
git clone https://github.com/PhyAgentOS/PhyAgentOS-core.git
cd PhyAgentOS-core
python -m venv .venv
source .venv/bin/activate          # Windows PowerShell: .venv\Scripts\Activate.ps1

# 构建 Agent Core worker 并以可编辑模式安装
bash scripts/build_agent_core.sh
python -m pip install -e .
```

wheel 包已包含构建好的 Agent worker 和运行时资源。构建细节与 JSONL 协议见 [Agent Core](PhyAgentOS/agent_core/README.md) 和 [Agent Model](PhyAgentOS/agent_model/README.md)。

### 4.3 配置模型与 Skill Hub

首次交互运行 `paos agent` 时，若尚未配置凭据会自动启动向导，之后也可以随时执行 `paos setup` 修改。预设支持 DeepSeek、OpenAI、OpenRouter 以及自定义 OpenAI-compatible 端点，配置写入 `~/.PhyAgentOS/config.json` 的 `agentHost.model`。

凭据支持三种方式：
- `key`：API Key 保存在 `~/.PhyAgentOS/agent/auth.json`（权限 `0600`）
- `env`：读取当前 shell 已导出的环境变量
- `none`：仅用于无需鉴权的自定义端点

`paos agent -m` 等非交互模式不会弹窗询问，缺凭据会直接退出。

Skill Hub 对应的 Resource Registry 地址可在 `~/.PhyAgentOS/config.json` 中通过 `resourceRegistry.url` 指定，也可用环境变量 `PAOS_RESOURCE_REGISTRY_URL` 临时覆盖：

```bash
export PAOS_RESOURCE_REGISTRY_URL=https://paos-resource-platform.dev.x-era.com
```

完整配置示例（键名同时兼容 camelCase 和 snake_case，旧版顶层 `runtime`、`forge.gatewayUrl` 等字段会被拒绝）：

```json
{
  "resourceRegistry": {
    "url": "https://paos-resource-platform.dev.x-era.com"
  },
  "agentHost": {
    "codingTools": true,
    "model": {
      "provider": "openai-compatible",
      "model": "deepseek-chat",
      "baseUrl": "https://api.deepseek.com/v1",
      "apiKeyEnv": "DEEPSEEK_API_KEY"
    }
  }
}
```

<a id="agent-usage"></a>
## 5. 内置 Agent

```bash
# 交互对话与会话恢复
paos agent
paos agent -c <conversation-id>

# 单次非交互执行（需提前配好凭据）
paos agent -m "列出已安装的 Skill，说说哪些能力现在可用"

# 临时覆盖模型与推理参数
paos agent --provider openai-compatible --model <model-id> --base-url <url> --api-key-env <ENV_NAME>
paos agent --model-input text,image --thinking-level medium
paos agent --no-coding-tools
```

常用参数还包括 `--context-window`、`--reserve-tokens`、`--keep-recent-tokens`、`--reasoning/--no-reasoning` 和 `--system-prompt`。本地无真实模型测试时可加 `--provider fake --fake-response "..."`。

会话内斜杠命令：

| 命令 | 说明 |
| --- | --- |
| `/compact [instructions]` | 手动压缩当前会话上下文 |
| `/cancel` | 取消当前会话绑定的任务 |
| `/pause` | 保留运行中任务并退出，之后可用 `paos agent -c <conversation-id>` 恢复 |
| `/exit` · `/quit` · Ctrl+C | 请求清理后退出（中断恢复见[任务清理与恢复](docs/forge/README_zh.md#8-宿主任务模型)） |

工具权限与人工确认规则：

| 工具类别 | 默认只读 | 需终端人工确认 |
| --- | --- | --- |
| Skill 管理 | `forge_skill_list`、`search`、`inspect`、`read`、`doctor`、`forge_runtime_status`、`logs` | `forge_skill_install`、`forge_runtime_start`、`forge_runtime_stop` |
| Forge 调用（仅活动 Runtime 时可见） | 只读查询与状态读取 | 发起 Action 或 Session |

本地工具中，`image` 可向视觉模型传入本地图片，编码工具（`read`、`bash`、`edit`、`write`、`grep`、`find`、`ls`）默认开启且不逐条弹窗确认，每次调用写入本地审计日志（可用 `--no-coding-tools` 关闭）。`paos agent -m` 等非交互模式没有确认入口，所有需要确认的操作都会被拒绝。会话与扩展文件默认位于 `~/.PhyAgentOS/agent/`（包含 `auth.json`、`conversations/`、`sessions/`，也可放置 `models.json`、`mcp.json`、`skills/`、`extensions/`、`prompts/`）。

<a id="skill-usage"></a>
## 6. 管理 Skill 与 Forge Node

`paos skill` 可以直接管理物理执行层，不需要启动 Agent 或安装 Node.js：

```bash
# 检索、安装与维护 Skill
paos skill search <skill-name>
paos skill install <skill-name>                # 加 --yes / -y 跳过确认
paos skill update <skill-name>
paos skill inspect <skill-name>
paos skill list
paos skill remove <skill-name>

# 启停托管 profile 并查看日志
paos skill start <skill-name> --profile <profile>
paos skill status <skill-name>
paos skill logs <skill-name>
paos skill stop <skill-name>
```

安装本地归档或静态索引：

```bash
paos skill install /path/to/<skill-name>-<version>.tar.gz --local
paos skill install <skill-name> --index /path/to/index.json
```

按 Skill lock 安装并校验 Node 归档：

```bash
paos forge-node install <skill-name> <node-id>
paos forge-node install <skill-name> <node-id> --archive /path/to/<node>.tar.gz
paos forge-node verify <skill-name> <node-id>
```

`paos skill start` 会检查 Dora CLI 并按需拉起本地 Dora 服务，等待 Gateway `/tools` 与全部必需的 Tool context 就绪后返回。Gateway URL 仅取自当前活动 Skill 的 manifest，启动后 `paos agent` 会自动识别其工具。

<a id="quickstart-examples"></a>
## 7. 示例

| 平台 | 内容 | 指南 |
| --- | --- | --- |
| Piper MuJoCo 仿真 | Dora 与 Skill 安装、关节/末端控制与停止恢复 | [MuJoCo Quickstart](docs/quickstart-mujoco_zh.md) |
| Piper 机械臂 | Skill 安装、CAN 配置、真机启动与工具检查 | [Piper 快速启动](example/quickstart/piper-quickstart.md) |
| LIBERO-10 评测 | Skill/Node 安装、π0.5 权重配置与 50 集评测 | [LIBERO 快速启动](example/quickstart/libero-quickstart.md) |
| 仿真入门 | 安装上游 Skill、派生自定义 profile 与运行录像 Node | [新手仿真教程](example/beginner-simulation/README_zh.md) |

<a id="documentation"></a>
## 8. 文档

| 主题 | 入口 |
| --- | --- |
| Agent Core 构建与通信协议 | [Agent Core](PhyAgentOS/agent_core/README.md) · [Agent Model](PhyAgentOS/agent_model/README.md) |
| 下载、配置与运行恢复 | [FAQ](docs/FAQ_zh.md) |
| `paos` CLI 使用 | [用户手册](docs/zh/02-user-manual.md) |
| 从零构建 Node、编排 Skill 与本地验收 | [Skill 生态开发指南](docs/user_development_guide/skill_ecosystem/README_zh.md) |
| Skill 开发与机器人接入（Physical Execution Layer） | [Physical Execution 开发指南（原 TrackB）](docs/user_development_guide/track_b/README_zh.md) |
| Physical Execution Layer 接口规范 | [Forge Tool API](docs/forge/README_zh.md) |
| 在 robot-control-sim 中替换机械臂 | [Piper X 二次开发 demo](docs/user_development_guide/PIPER_X_DEMO_zh.md) |
| Core 源码开发与测试 | [Core 开发者手册](docs/zh/03-developer-manual.md) |
| 评测结果与口径 | [Benchmark 文档](docs/benchmarks.md) |
| 版本动态、v2.0 预览说明与 v1.x 使用 | [版本说明](docs/releases_zh.md) · [CHANGELOG](CHANGELOG.md) |
| 全部文档目录 | [文档索引](docs/README_zh.md) |

## 9. 参与贡献

欢迎在 Agentic Orchestration Layer（`agent_host`、`agent_core`、`agent_model`、TUI）和 Physical Execution Layer（Forge Tool API、Dora Node、Skill 组装、机器人与仿真接入）提交 PR。开发流程、评审要求与资源登记方式见[贡献指南](CONTRIBUTING_zh.md)。

<details>
<summary>开发检查命令</summary>

```bash
# Python
python -m pip install -e ".[dev]"
pytest
ruff check PhyAgentOS tests
python -m compileall -q PhyAgentOS tests

# Node.js / TypeScript
bash scripts/build_agent_core.sh
cd PhyAgentOS && npm test
```

</details>

[Discord](https://discord.gg/YJztZ4wUM) · [X](https://x.com/phyagentos) · [Bilibili](https://space.bilibili.com/3546880296355920) · [LinkedIn](https://www.linkedin.com/in/phyagent-os-252372401/) · [小红书](https://www.xiaohongshu.com/user/profile/673d83e3000000001c01a183)

## 10. 引用与致谢

如果 PhyAgentOS 对你的研究有帮助，欢迎引用我们的[技术报告](https://arxiv.org/abs/2607.16636)。

```bibtex
@article{liu2026phyagentos,
  title={PhyAgentOS: A Self-Evolving Operating System for Embodied Agents with Decoupled Cognitive Planning and Physical Execution},
  author={Liu, Yang and Chen, Weixing and Song, Xinshuai and Pu, Tao and Mo, Siwen and Bai, Yongjie and Chen, Zihao and Sun, Qianran and Zhong, Liruo and Shen, Ying and others},
  journal={arXiv preprint arXiv:2607.16636},
  year={2026}
}
```

感谢 MuJoCo、ROS、各开放基准维护者以及所有贡献者。

---

<div align="center">
  <p>由 <b>中山大学 HCP 实验室</b>、<b>鹏城实验室</b> 与 <b>拓元智慧</b> 联合开发。</p>
  <img src="docs/imgs/HCP.jpg" alt="HCP Lab" height="64">&nbsp;&nbsp;
  <img src="docs/imgs/Pengcheng.png" alt="Peng Cheng Laboratory" height="64">&nbsp;&nbsp;
  <img src="docs/imgs/logo-xera-mark.png" alt="X-Era Lab" height="64">
  <p><sub>MIT License · Copyright © 2025–2026 PhyAgentOS</sub></p>
</div>
