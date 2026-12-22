<div align="center">
  <img src="docs/imgs/logo_en.png" alt="PhyAgentOS" width="460">
  <h3>Agentic Runtime and Physical Execution Framework for Embodied Agents</h3>
  <p>
    <a href="https://arxiv.org/abs/2607.16636">Technical Report</a> ·
    <a href="https://phy-agent-os.net/">Website</a> ·
    <a href="docs/README.md">Documentation</a> ·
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
    <a href="#what">Overview</a> ·
    <a href="#architecture">Architecture</a> ·
    <a href="#quick-start">Install</a> ·
    <a href="#agent-usage">Built-in Agent</a> ·
    <a href="#skill-usage">Skills &amp; Nodes</a> ·
    <a href="#quickstart-examples">Examples</a> ·
    <a href="#documentation">Docs</a>
  </p>
</div>

---

<a id="what"></a>
## Overview

PhyAgentOS splits embodied agents into two layers, **Agentic Runtime** and **Physical Execution**. The upper layer handles conversation, planning, and tool scheduling. The lower layer manages robot Skills, Dora processes, and the Forge Tool API.

This repository ships the built-in PAOS Agent (Python Host and Node.js/TypeScript Core), the PAOS CLI, the Forge Tool API client, and the Skill Runtime.

> [!NOTE]
> Concrete robot Skills, Nodes, model weights, and simulation assets are distributed separately.

| Layer | Capabilities |
| --- | --- |
| **Agentic Runtime** | Connects to OpenAI-compatible endpoints (DeepSeek, OpenAI, OpenRouter, custom URLs) and built-in model providers, with `models.json` and a local `fake` test mode. Supports streaming, reasoning levels, persistent sessions, restart recovery, and context compaction. |
| **Tools & approval** | The Host bridges Skill tools, Forge tools, the `image` tool, and built-in coding tools (`--coding-tools`, enabled by default). Installing or starting/stopping Skills and launching Actions or Sessions require interactive terminal approval and are denied in non-interactive mode; local coding tools (`bash`, `edit`, `write`, etc.) run without per-call approval prompts. |
| **Physical Execution** | Installs Skill Bundles from a Resource Registry, static index, or local archive, and verifies and installs locked Forge Node archives against the SHA-256 digest in the Skill lock. |
| **Runtime & API** | Only one explicitly started Skill profile owns the Dora dataflow, and its manifest is the sole source of the Gateway URL. Discovery, context, Query, Action, and Session share one HTTP contract with explicit invocation IDs. |

<a id="architecture"></a>
## Architecture

![PhyAgentOS architecture diagram](docs/imgs/architecture_en.svg)

| Module | Layer | Role |
| --- | --- | --- |
| `PhyAgentOS/agent_host` | Agentic Runtime | Python Host handling conversation binding, tool policy, human approval, Skill/Forge tool bridging, the `image` tool, and task records. |
| `PhyAgentOS/agent_core` | Agentic Runtime | Node.js/TS Core worker handling JSONL stdio messaging, session persistence and compaction, retries, optional coding tools, and MCP, codemode, and tool-search extensions loaded from `~/.PhyAgentOS/agent/`. |
| `PhyAgentOS/agent_model` | Agentic Runtime | TypeScript model configuration and provider protocols. |
| `PhyAgentOS/forge` | Physical Execution | Async `ForgeToolClient` and task-bound Query, Action, and Session operations. |
| `PhyAgentOS/skill_runtime` | Physical Execution | Manifest v2 parsing, archive validation, Registry download cache, Skill and Node installation, and Dora lifecycle management. |
| `PhyAgentOS/cli` · `interfaces/tui` | CLI & TUI | `paos agent`, `paos setup`, `paos skill`, and `paos forge-node` commands plus the terminal chat interface. |

<a id="quick-start"></a>
## Install and configure

Prerequisites:
- Python 3.11 or 3.12 and Git.
- Node.js >= 22.19.0 (verified on Node 24). Running `paos agent` requires `node` on `PATH`, and building from source also requires `npm`. If you only use `paos skill` or `paos forge-node`, Node.js is not required.
- Dora CLI v0.4.1 (`dora-message` v0.7.0), required only when starting a managed profile with `paos skill start`.

```bash
git clone https://github.com/PhyAgentOS/PhyAgentOS-core.git
cd PhyAgentOS-core
python -m venv .venv
source .venv/bin/activate
bash scripts/build_agent_core.sh  # builds the Agent Core worker, requires Node.js >= 22.19.0 and npm
python -m pip install -e .
```

On Windows PowerShell, replace the activation command with `.venv\Scripts\Activate.ps1`.

The wheel already bundles the built Agent worker and runtime assets. For source build details and the wire protocol, see [Agent Core](PhyAgentOS/agent_core/README.md) and [Agent Model](PhyAgentOS/agent_model/README.md).

### Configure a model

The first time you run `paos agent` interactively without credentials, a setup wizard opens automatically. You can rerun `paos setup` anytime.

- Presets cover DeepSeek, OpenAI, OpenRouter, and custom OpenAI-compatible endpoints.
- Three authentication modes are supported.
  - `key` stores the API key in `~/.PhyAgentOS/agent/auth.json` with mode `0600`.
  - `env` reads an environment variable that is already exported in your shell.
  - `none` is available for custom endpoints without authentication.
- Selected model settings are written to `agentHost.model` in `~/.PhyAgentOS/config.json`.

`paos agent -m` never prompts and exits with an error if credentials are missing. Run `paos setup` or set the environment variable before calling it from scripts.

### Configure the Resource Registry

Point `resourceRegistry.url` in `~/.PhyAgentOS/config.json` at your target Registry, or set an environment variable for one shell:

```bash
export PAOS_RESOURCE_REGISTRY_URL=https://paos-resource-platform.dev.x-era.com
```

Example config (keys accept both camelCase and snake_case, and legacy top-level `runtime` or `forge.gatewayUrl` fields are rejected):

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
## Built-in Agent

```bash
# Interactive chat
paos agent

# Resume an existing conversation
paos agent -c <conversation-id>

# Single-shot run (non-interactive, requires credentials)
paos agent -m "List installed Skills and tell me which capabilities are ready"

# Override model settings (local coding tools are enabled by default)
paos agent --provider openai-compatible --model <model-id> --base-url <url> --api-key-env <ENV_NAME>
paos agent --model-input text,image --thinking-level medium
paos agent --no-coding-tools  # disable local coding tools when not wanted
```

Use `/compact [instructions]` to compact context and `/cancel` to cancel this conversation’s task.
`/exit`, `/quit` and Ctrl+C request cleanup. Use `/pause` to leave the task running and resume with
`paos agent -c <conversation-id>`. For an interrupted benchmark, see [ordered cleanup and recovery](docs/forge/README.md#8-host-task-model).

Other common flags include `--context-window`, `--reserve-tokens`, `--keep-recent-tokens`, `--reasoning/--no-reasoning`, and `--system-prompt`. For local testing without a real model, pass `--provider fake --fake-response "..."`.

Tool and approval rules:
- For Skill management, `forge_skill_list`, `search`, `inspect`, `read`, `doctor`, and `forge_runtime_status`, `logs` are read-only. `forge_skill_install`, `forge_runtime_start`, and `forge_runtime_stop` require terminal approval.
- Forge tools are exposed only while a Skill runtime is active, covering read-only queries and task-bound `forge_tool_*` and `forge_task_*` operations. Starting an Action or Session requires terminal approval.
- The built-in `image` tool loads local images for vision models. Local coding tools (`read`, `bash`, `edit`, `write`, `grep`, `find`, `ls`) are enabled by default (config `agentHost.codingTools`, `--no-coding-tools` to disable) and run without per-call approval prompts; every call is written to the Host local audit file.
- Non-interactive runs such as `paos agent -m` have no approval prompt, so any operation requiring approval is denied.

Conversations and extensions live under `~/.PhyAgentOS/agent/` (`auth.json`, `conversations/`, `sessions/`), where you can also place `models.json`, `mcp.json`, `skills/`, `extensions/`, and `prompts/`.

<a id="skill-usage"></a>
## Manage Skills and Forge Nodes

```bash
paos skill search <skill-name>
paos skill install <skill-name>        # add --yes / -y to skip confirmation
paos skill update <skill-name>
paos skill inspect <skill-name>
paos skill list
paos skill remove <skill-name>

paos skill start <skill-name> --profile <profile>
paos skill status <skill-name>
paos skill logs <skill-name>
paos skill stop <skill-name>
```

Install from a local archive or static index:

```bash
paos skill install /path/to/<skill-name>-<version>.tar.gz --local
paos skill install <skill-name> --index /path/to/index.json
```

Install and verify a Node archive pinned by a Skill lock:

```bash
paos forge-node install <skill-name> <node-id>
paos forge-node install <skill-name> <node-id> --archive /path/to/<node>.tar.gz
paos forge-node verify <skill-name> <node-id>
```

`paos skill start` checks the Dora CLI, starts local Dora services when needed, launches the selected profile, and waits until Gateway `/tools` and every required Tool context are ready. The active Skill manifest is the only source of the Gateway URL. Once running, `paos agent` picks up its tools automatically. Use `paos skill status` or `logs` to inspect the runtime and `paos skill stop` to shut it down.

<a id="quickstart-examples"></a>
## Examples

| Platform | Coverage | Guide |
| --- | --- | --- |
| Piper MuJoCo simulation | Dora and Skill setup, joint/Cartesian control, and shutdown recovery | [MuJoCo Quickstart](docs/quickstart-mujoco.md) |
| Piper robot arm | Skill installation, CAN setup, hardware startup, and tool checks | [Piper quickstart (Chinese)](example/quickstart/piper-quickstart.md) |
| LIBERO-10 benchmark | Skill/Node installation, π0.5 weights, model config, and a 50-episode run | [LIBERO quickstart (Chinese)](example/quickstart/libero-quickstart.md) |
| Begin from simulation | Install an upstream Skill, create a derived profile, and run a recorder Node | [Beginner simulation](example/beginner-simulation/README.md) |

<a id="documentation"></a>
## Documentation

| Topic | Entry |
| --- | --- |
| Agent Core build and protocol | [Agent Core](PhyAgentOS/agent_core/README.md) · [Agent Model](PhyAgentOS/agent_model/README.md) |
| Downloads, configuration, and recovery | [FAQ](docs/FAQ.md) |
| `paos` CLI usage | [User manual](docs/en/02-user-manual.md) |
| Build a Skill or connect a robot (Physical Execution) | [Physical Execution guide (formerly TrackB)](docs/user_development_guide/track_b/README.md) |
| Physical Execution API contract | [Forge Tool API](docs/forge/README.md) |
| Adapt robot-control-sim to another arm | [Piper X demo](docs/user_development_guide/PIPER_X_DEMO.md) |
| Core development and tests | [Core developer manual](docs/en/03-developer-manual.md) |
| Benchmark results and evaluation context | [Benchmark docs](docs/benchmarks.md) |
| Full documentation index | [Documentation index](docs/README.md) |

## Contributing

Pull requests are welcome across both **Agentic Runtime** (`agent_host`, `agent_core`, `agent_model`, TUI) and **Physical Execution** (Forge Tool API, Dora Nodes, Skill packaging, and robot or simulator integration). See the [contribution guide](CONTRIBUTING.md) for local workflows, source review, and maintainer-managed resource registration.

<details>
<summary>Development checks</summary>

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

[Discord](https://discord.gg/YJztZ4wUM) · [X](https://x.com/phyagentos) · [Bilibili](https://space.bilibili.com/3546880296355920) · [LinkedIn](https://www.linkedin.com/in/phyagent-os-252372401/) · [Xiaohongshu](https://www.xiaohongshu.com/user/profile/673d83e3000000001c01a183)

## Citation and acknowledgements

If PhyAgentOS helps your research, please cite our [technical report](https://arxiv.org/abs/2607.16636).

```bibtex
@article{liu2026phyagentos,
  title={PhyAgentOS: A Self-Evolving Operating System for Embodied Agents with Decoupled Cognitive Planning and Physical Execution},
  author={Liu, Yang and Chen, Weixing and Song, Xinshuai and Pu, Tao and Mo, Siwen and Bai, Yongjie and Chen, Zihao and Sun, Qianran and Zhong, Liruo and Shen, Ying and others},
  journal={arXiv preprint arXiv:2607.16636},
  year={2026}
}
```

Thanks to the maintainers of MuJoCo, ROS, and the open benchmarks, and to every contributor.

---

<div align="center">
  <p>Jointly developed by <b>Sun Yat-sen University HCP Lab</b>, <b>Peng Cheng Laboratory</b>, and <b>X-Era Lab</b>.</p>
  <img src="docs/imgs/HCP.jpg" alt="HCP Lab" height="64">&nbsp;&nbsp;
  <img src="docs/imgs/Pengcheng.png" alt="Peng Cheng Laboratory" height="64">&nbsp;&nbsp;
  <img src="docs/imgs/logo-xera-mark.png" alt="X-Era Lab" height="64">
  <p><sub>MIT License · Copyright © 2025–2026 PhyAgentOS</sub></p>
</div>
