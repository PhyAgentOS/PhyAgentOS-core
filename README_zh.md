<div align="center">
  <img src="docs/imgs/logo_en.png" alt="PhyAgentOS" width="460">
  <h3>面向具身智能体的 Agentic Runtime 与 Physical Execution 框架</h3>
  <p>
    <a href="https://arxiv.org/abs/2607.16636">技术报告</a> ·
    <a href="https://phy-agent-os.net/">官网</a> ·
    <a href="docs/README_zh.md">文档</a> ·
    <a href="https://discord.gg/YJztZ4wUM">Discord</a>
  </p>
  <p>
    <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-4264ce" alt="MIT License"></a>
    <img src="https://img.shields.io/badge/Python-3.11%2B-4264ce?logo=python&amp;logoColor=white" alt="Python 3.11 or newer">
    <img src="https://img.shields.io/badge/Node.js-22.19%2B-4264ce?logo=node.js&amp;logoColor=white" alt="Node.js 22.19 or newer">
    <a href="CHANGELOG.md"><img src="https://img.shields.io/badge/Release-v2.0.0-4264ce" alt="Release v2.0.0"></a>
    <a href="https://github.com/PhyAgentOS/PhyAgentOS-core/stargazers"><img src="https://img.shields.io/github/stars/PhyAgentOS/PhyAgentOS-core?style=flat&amp;color=4264ce" alt="GitHub stars"></a>
  </p>
  <p><a href="README.md">English</a> · <a href="README_zh.md">简体中文</a></p>
  <p>
    <a href="#what">简介</a> ·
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
## 简介

PhyAgentOS 把具身智能体拆成 **Agentic Runtime** 和 **Physical Execution** 两层。上层负责对话、规划和工具调度，下层负责机器人 Skill、Dora 进程和 Forge Tool API。

本仓库包含内置 PAOS Agent（Python Host 和 Node.js/TypeScript Core）、PAOS CLI、Forge Tool API 客户端和 Skill Runtime。

> [!NOTE] 具体的机器人 Skill、Node、模型权重和仿真资产单独分发.

| 层面 | 主要能力 |
| --- | --- |
| **Agentic Runtime** | 接入 OpenAI-compatible（DeepSeek、OpenAI、OpenRouter、自定义端点）与内置模型 provider，支持 `models.json` 和本地 `fake` 测试模式。提供流式输出、推理等级、会话持久化、重启恢复和上下文压缩。 |
| **工具与确认** | Host 负责桥接 Skill 工具、Forge 工具、`image` 图像工具和内置编码工具（`--coding-tools`，默认开启）。安装或启停 Skill、发起 Action/Session 需要终端人工确认，非交互模式会拒绝；本地编码工具（`bash`、`edit`、`write` 等）执行时不逐条弹窗审批。 |
| **Physical Execution** | 从 Resource Registry、静态索引或本地包安装 Skill Bundle，按 Skill lock 里的 SHA-256 校验并安装对应版本的 Forge Node。 |
| **运行与接口** | 每次只显式启动一个 Skill profile 的 Dora dataflow，Gateway URL 只从当前活动的 Skill manifest 读取。Discovery、context、Query、Action 和 Session 共用一套 HTTP 接口，每次调用带独立的 invocation 标识。 |

<a id="architecture"></a>
## 架构

![PhyAgentOS 架构图](docs/imgs/architecture_zh.svg)

| 模块 | 层次 | 说明 |
| --- | --- | --- |
| `PhyAgentOS/agent_host` | Agentic Runtime | Python Host，负责会话绑定、工具策略、人工确认、Skill/Forge 工具桥接、`image` 工具和任务记录。 |
| `PhyAgentOS/agent_core` | Agentic Runtime | Node.js/TS Core worker，负责 JSONL stdio 通信、会话记录与压缩、重试和可选编码工具，加载 `~/.PhyAgentOS/agent/` 下的 MCP、codemode 和 tool-search 扩展。 |
| `PhyAgentOS/agent_model` | Agentic Runtime | TypeScript 模型配置与 provider 协议。 |
| `PhyAgentOS/forge` | Physical Execution | 异步 `ForgeToolClient`，以及绑定任务的 Query / Action / Session 操作封装。 |
| `PhyAgentOS/skill_runtime` | Physical Execution | Manifest v2 解析、归档校验、Registry 下载缓存、Skill/Node 安装和 Dora 生命周期管理。 |
| `PhyAgentOS/cli` · `interfaces/tui` | CLI 与交互 | `paos agent`、`paos setup`、`paos skill`、`paos forge-node` 命令与终端对话界面。 |

<a id="quick-start"></a>
## 安装与配置

环境要求如下：
- Python 3.11 或 3.12、Git。
- Node.js ≥ 22.19.0（在 Node 24 下验证过）。跑 `paos agent` 需要 `PATH` 里有 `node`，源码构建还需要 `npm`。只用 `paos skill` 或 `paos forge-node` 可以不装 Node.js。
- Dora CLI v0.4.1（`dora-message` v0.7.0），只有 `paos skill start` 启动托管 profile 时才需要。

```bash
git clone https://github.com/PhyAgentOS/PhyAgentOS-core.git
cd PhyAgentOS-core
python -m venv .venv
source .venv/bin/activate
bash scripts/build_agent_core.sh  # 构建 Agent Core worker，需要 Node.js >= 22.19.0 和 npm
python -m pip install -e .
```

Windows PowerShell 把激活命令换成 `.venv\Scripts\Activate.ps1`。

wheel 包已经带了构建好的 Agent worker 和运行时资源。源码构建细节和通信协议见 [Agent Core 说明](PhyAgentOS/agent_core/README.md) 和 [Agent Model 说明](PhyAgentOS/agent_model/README.md)。

### 配置模型

首次交互跑 `paos agent` 时，如果没配凭据会自动弹出向导，平时也可以随时跑 `paos setup` 修改。

- 预设支持 DeepSeek、OpenAI、OpenRouter，也可以填自定义 OpenAI-compatible 端点。
- 认证支持三种方式。
  - `key` 把 API Key 存在 `~/.PhyAgentOS/agent/auth.json`（权限 `0600`）。
  - `env` 读取环境变量，需先在当前 shell 里 export。
  - `none` 仅自定义端点可用，适用于不带鉴权的服务。
- 选好的模型会写入 `~/.PhyAgentOS/config.json` 的 `agentHost.model`。

`paos agent -m` 不会交互提问，缺凭据直接报错退出。写脚本前请先跑 `paos setup` 或设好环境变量。

### 配置 Resource Registry

在 `~/.PhyAgentOS/config.json` 里把 `resourceRegistry.url` 指向目标 Registry，或者临时设环境变量：

```bash
export PAOS_RESOURCE_REGISTRY_URL=https://paos-resource-platform.dev.x-era.com
```

配置文件示例（键名兼容 camelCase 和 snake_case，旧版顶层 `runtime`、`forge.gatewayUrl` 等字段会直接报错）。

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
## 内置 Agent

```bash
# 交互对话
paos agent

# 接着之前的会话聊
paos agent -c <conversation-id>

# 单次执行（非交互，需要提前配好凭据）
paos agent -m "列出已安装的 Skill，说说哪些能力现在可用"

# 临时换模型（本地编码工具默认开启）
paos agent --provider openai-compatible --model <model-id> --base-url <url> --api-key-env <ENV_NAME>
paos agent --model-input text,image --thinking-level medium
paos agent --no-coding-tools  # 不想用时关闭本地编码工具
```

用 `/compact [instructions]` 手动压缩上下文，用 `/cancel` 取消当前会话的任务。
`/exit`、`/quit` 和 Ctrl+C 会请求清理。需要保留任务时用 `/pause` 离开，再用
`paos agent -c <conversation-id>` 恢复。评测中断后可参考[任务清理与恢复](docs/forge/README_zh.md#8-宿主任务模型)。

其他常用参数还有 `--context-window`、`--reserve-tokens`、`--keep-recent-tokens`、`--reasoning/--no-reasoning` 和 `--system-prompt`。不接真实模型做本地测试时，可以加上 `--provider fake --fake-response "..."`。

工具与确认规则如下。
- Skill 管理工具中，`forge_skill_list`、`search`、`inspect`、`read`、`doctor` 和 `forge_runtime_status`、`logs` 都是只读的。`forge_skill_install`、`forge_runtime_start`、`forge_runtime_stop` 需要终端确认。
- Forge 工具只在有活动 Skill Runtime 时才会挂出来，包含只读查询和任务绑定的 `forge_tool_*`、`forge_task_*`。发起 Action 或 Session 必须经过终端确认。
- 内置 `image` 工具可以把本地图片喂给视觉模型。本地编码工具（`read`、`bash`、`edit`、`write`、`grep`、`find`、`ls`）默认开启（配置 `agentHost.codingTools`，可用 `--no-coding-tools` 关闭），执行时不逐条确认，每次调用都会写入 Host 本地审计文件。
- `paos agent -m` 等非交互模式没有确认入口，所有需要确认的操作都会被拒绝。

会话和扩展文件默认在 `~/.PhyAgentOS/agent/`，里面有 `auth.json`、`conversations/`、`sessions/`，需要的话也可以放 `models.json`、`mcp.json`、`skills/`、`extensions/`、`prompts/`。

<a id="skill-usage"></a>
## 管理 Skill 与 Forge Node

```bash
paos skill search <skill-name>
paos skill install <skill-name>        # 加 --yes / -y 跳过确认
paos skill update <skill-name>
paos skill inspect <skill-name>
paos skill list
paos skill remove <skill-name>

paos skill start <skill-name> --profile <profile>
paos skill status <skill-name>
paos skill logs <skill-name>
paos skill stop <skill-name>
```

也可以直接装本地归档或静态索引：

```bash
paos skill install /path/to/<skill-name>-<version>.tar.gz --local
paos skill install <skill-name> --index /path/to/index.json
```

按 Skill lock 安装和校验 Node 归档：

```bash
paos forge-node install <skill-name> <node-id>
paos forge-node install <skill-name> <node-id> --archive /path/to/<node>.tar.gz
paos forge-node verify <skill-name> <node-id>
```

`paos skill start` 会先检查 Dora CLI，必要时拉起本地 Dora 服务，再启动指定 profile，直到 Gateway `/tools` 和所有必需的 Tool context 就绪。Gateway URL 只取自当前活动 Skill 的 manifest。启动后，`paos agent` 会自动看到它的工具。平时可以用 `paos skill status` 或 `logs` 查看状态，用 `paos skill stop` 停止。

<a id="quickstart-examples"></a>
## 示例

| 平台 | 内容 | 指南 |
| --- | --- | --- |
| Piper MuJoCo 仿真 | Dora 与 Skill 安装、关节/末端控制、停止恢复 | [MuJoCo Quickstart](docs/quickstart-mujoco_zh.md) |
| Piper 机械臂 | Skill 安装、CAN 配置、真机启动与工具检查 | [Piper 快速启动](example/quickstart/piper-quickstart.md) |
| LIBERO-10 评测 | Skill/Node 安装、π0.5 权重、模型配置与 50 集评测 | [LIBERO 快速启动](example/quickstart/libero-quickstart.md) |
| 仿真入门 | 安装上游 Skill、改出派生 profile、跑录像 Node | [新手仿真教程](example/beginner-simulation/README_zh.md) |

<a id="documentation"></a>
## 文档

| 想看什么 | 入口 |
| --- | --- |
| Agent Core 构建与通信协议 | [Agent Core](PhyAgentOS/agent_core/README.md) · [Agent Model](PhyAgentOS/agent_model/README.md) |
| 下载、配置与运行恢复 | [FAQ](docs/FAQ_zh.md) |
| `paos` CLI 使用 | [用户手册](docs/zh/02-user-manual.md) |
| 开发 Skill 或接入新机器人（Physical Execution） | [Physical Execution 开发指南（原 TrackB）](docs/user_development_guide/track_b/README_zh.md) |
| Physical Execution 接口契约 | [Forge Tool API](docs/forge/README_zh.md) |
| 给 robot-control-sim 换另一款机械臂 | [Piper X 二次开发 demo](docs/user_development_guide/PIPER_X_DEMO_zh.md) |
| Core 源码开发与测试 | [Core 开发者手册](docs/zh/03-developer-manual.md) |
| 评测结果与口径 | [Benchmark 文档](docs/benchmarks.md) |
| 全部文档目录 | [文档索引](docs/README_zh.md) |

## 参与贡献

**Agentic Runtime**（`agent_host`、`agent_core`、`agent_model`、TUI）和 **Physical Execution**（Forge Tool API、Dora Node、Skill 组装、机器人与仿真接入）都欢迎 PR。本地开发、源码评审和资源登记流程见[贡献指南](CONTRIBUTING_zh.md)。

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

## 引用与致谢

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
