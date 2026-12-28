<div align="center">
  <img src="docs/imgs/logo_en.png" alt="PhyAgentOS" width="460">
  <h3>Recursive Self-Improvement Infrastructure for Physical Agents</h3>
  <p>
    <a href="https://arxiv.org/abs/2607.16636">Technical Report</a> ·
    <a href="https://phy-agent-os.net/">Website</a> ·
    <a href="https://paos-platform-web.dev.x-era.com/#/catalog">Skill Hub</a> ·
    <a href="docs/README.md">Documentation</a> ·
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
    <a href="#what">Overview</a> ·
    <a href="#skill-hub">Skill Hub</a> ·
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
## 1. Overview

PhyAgentOS splits embodied systems into the Agentic Orchestration Layer and the Physical Execution Layer. The upper layer handles instructions, planning, and tool use. The lower layer manages skills, simulation, and robots.

This repository ships the built-in Agent, CLI, and skill runtime management. This is the `v2.0.0.pre1` preview release ahead of `v2.0.0`. The upgraded built-in Agent enables local coding and image verification by default, driving the Physical Execution Layer directly with a general-purpose VLM without RSI or task-specific tuning, outperforming the legacy Agent and external plugin hosts by 13–20 percentage points with fewer steps and zero external timeouts in matched zero-tuning LIBERO-Spatial comparisons. See [release notes and v1.x usage](docs/releases.md) and [CHANGELOG](CHANGELOG.md) for current preview limitations, earlier news, and how to stay on `v1.2.0`.

> [!NOTE]
> Concrete robot Skills, Nodes, model weights, and simulation assets are distributed separately and can be browsed in [Skill Hub](https://paos-platform-web.dev.x-era.com/#/catalog).

<a id="skill-hub"></a>
## 2. Skill Hub

In PhyAgentOS, Skills work like apps on the OS. They can be built independently, composed as needed, and updated over time. We maintain this ecosystem in [Skill Hub](https://paos-platform-web.dev.x-era.com/#/catalog), covering reasoning and planning, simulation and data collection, model training and evaluation, control and tool use (such as RUA, ReKep, VLA, VWA, hybrid approaches, and classical MPC/PID), and real-world applications. Feedback from real robots feeds back into refining simulation environments, supporting real-to-sim-to-real transfer.

![Skill Hub workflow diagram](docs/imgs/skill-hub-flow_en.svg)

Published Skills from Skill Hub can be searched and installed directly from the CLI, such as these simulation benchmark environments:

```bash
# Search Skills in Skill Hub
paos skill search libero

# Install published simulation benchmark Skills by version
paos skill install libero --version 0.3.9-ubuntu20.1
paos skill install robotwin-benchmark --version 0.3.1
paos skill install calvin-benchmark --version 0.2.4
```

<a id="architecture"></a>
## 3. Architecture

![PhyAgentOS architecture diagram](docs/imgs/architecture_en.svg)

| Module | Layer | Role |
| --- | --- | --- |
| `PhyAgentOS/agent_host` | Agentic Orchestration Layer | Conversation binding, tool policy, human approval, Skill/Forge bridging, `image` tool, and task records |
| `PhyAgentOS/agent_core` | Agentic Orchestration Layer | Node.js/TS worker handling JSONL messaging, session compaction, retries, and `~/.PhyAgentOS/agent/` extensions |
| `PhyAgentOS/agent_model` | Agentic Orchestration Layer | Model configuration and multi-provider protocol adaptation |
| `PhyAgentOS/forge` | Physical Execution Layer | Async `ForgeToolClient` and task-bound Query / Action / Session operations |
| `PhyAgentOS/skill_runtime` | Physical Execution Layer | Manifest parsing, archive validation, Registry cache, Skill/Node installation, and Dora lifecycle |
| `PhyAgentOS/cli` · `interfaces/tui` | CLI & TUI | `paos agent`, `paos setup`, `paos skill`, and `paos forge-node` commands plus the terminal UI |

<a id="quick-start"></a>
## 4. Install and configure

### 4.1 Prerequisites

- Python 3.11 or 3.12 and Git
- Node.js >= 22.19.0 (verified on Node 24). Running `paos agent` requires `node`, and building from source requires `npm`. Using only `paos skill` or `paos forge-node` does not require Node.js
- Dora CLI v0.4.1 (`dora-message` v0.7.0), required only when starting a managed profile with `paos skill start`

### 4.2 Install from source

```bash
git clone https://github.com/PhyAgentOS/PhyAgentOS-core.git
cd PhyAgentOS-core
python -m venv .venv
source .venv/bin/activate          # Windows PowerShell: .venv\Scripts\Activate.ps1

# Build the Agent Core worker and install in editable mode
bash scripts/build_agent_core.sh
python -m pip install -e .
```

The wheel already bundles the built Agent worker and runtime assets. See [Agent Core](PhyAgentOS/agent_core/README.md) and [Agent Model](PhyAgentOS/agent_model/README.md) for source build details and the JSONL wire protocol.

### 4.3 Configure models and Skill Hub

The first time you run `paos agent` interactively without credentials, a setup wizard opens automatically. You can rerun `paos setup` anytime. Presets cover DeepSeek, OpenAI, OpenRouter, and custom OpenAI-compatible endpoints, saved to `agentHost.model` in `~/.PhyAgentOS/config.json`.

Three authentication modes are supported:
- `key`: stores the API key in `~/.PhyAgentOS/agent/auth.json` (mode `0600`)
- `env`: reads an environment variable already exported in your shell
- `none`: custom endpoints without authentication only

Non-interactive runs such as `paos agent -m` never prompt and exit with an error if credentials are missing.

Point `resourceRegistry.url` in `~/.PhyAgentOS/config.json` to the Resource Registry backing Skill Hub, or override it temporarily with `PAOS_RESOURCE_REGISTRY_URL`:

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
## 5. Built-in Agent

```bash
# Interactive chat and conversation resume
paos agent
paos agent -c <conversation-id>

# Single-shot non-interactive run (requires configured credentials)
paos agent -m "List installed Skills and tell me which capabilities are ready"

# Override model and reasoning parameters for one run
paos agent --provider openai-compatible --model <model-id> --base-url <url> --api-key-env <ENV_NAME>
paos agent --model-input text,image --thinking-level medium
paos agent --no-coding-tools
```

Other common flags include `--context-window`, `--reserve-tokens`, `--keep-recent-tokens`, `--reasoning/--no-reasoning`, and `--system-prompt`. For local testing without a real model, add `--provider fake --fake-response "..."`.

In-session slash commands:

| Command | Action |
| --- | --- |
| `/compact [instructions]` | Manually compact conversation context |
| `/cancel` | Cancel the task bound to this conversation |
| `/pause` | Leave the task running and exit to resume later via `paos agent -c <conversation-id>` |
| `/exit` · `/quit` · Ctrl+C | Request cleanup and exit (see [cleanup and recovery](docs/forge/README.md#8-host-task-model)) |

Tool access and approval rules:

| Tool group | Read-only | Terminal approval required |
| --- | --- | --- |
| Skill management | `forge_skill_list`, `search`, `inspect`, `read`, `doctor`, `forge_runtime_status`, `logs` | `forge_skill_install`, `forge_runtime_start`, `forge_runtime_stop` |
| Forge calls (active runtime only) | Read-only queries and status checks | Starting an Action or Session |

For local tools, `image` passes local images to vision models, and coding tools (`read`, `bash`, `edit`, `write`, `grep`, `find`, `ls`) are enabled by default without per-call prompts and logged to the local audit file (`--no-coding-tools` to disable). Non-interactive runs such as `paos agent -m` have no approval prompt, so any operation requiring approval is denied. Conversations and extensions live under `~/.PhyAgentOS/agent/` (`auth.json`, `conversations/`, `sessions/`), where you can also place `models.json`, `mcp.json`, `skills/`, `extensions/`, and `prompts/`.

<a id="skill-usage"></a>
## 6. Manage Skills and Forge Nodes

`paos skill` manages the Physical Execution Layer directly without starting the Agent or requiring Node.js:

```bash
# Search, install, and maintain Skills
paos skill search <skill-name>
paos skill install <skill-name>                # add --yes / -y to skip confirmation
paos skill update <skill-name>
paos skill inspect <skill-name>
paos skill list
paos skill remove <skill-name>

# Start, inspect, and stop a managed profile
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

`paos skill start` checks the Dora CLI, starts local Dora services when needed, and waits until Gateway `/tools` and every required Tool context are ready. The active Skill manifest is the sole source of the Gateway URL, and `paos agent` picks up its tools automatically once running.

<a id="quickstart-examples"></a>
## 7. Examples

| Platform | Coverage | Guide |
| --- | --- | --- |
| Piper MuJoCo simulation | Dora and Skill setup, joint/Cartesian control, and shutdown recovery | [MuJoCo Quickstart](docs/quickstart-mujoco.md) |
| Piper robot arm | Skill installation, CAN setup, hardware startup, and tool checks | [Piper quickstart (Chinese)](example/quickstart/piper-quickstart.md) |
| LIBERO-10 benchmark | Skill/Node installation, π0.5 weights, and a 50-episode run | [LIBERO quickstart (Chinese)](example/quickstart/libero-quickstart.md) |
| Begin from simulation | Install an upstream Skill, create a derived profile, and run a recorder Node | [Beginner simulation](example/beginner-simulation/README.md) |

<a id="documentation"></a>
## 8. Documentation

| Topic | Entry |
| --- | --- |
| Agent Core build and protocol | [Agent Core](PhyAgentOS/agent_core/README.md) · [Agent Model](PhyAgentOS/agent_model/README.md) |
| Downloads, configuration, and recovery | [FAQ](docs/FAQ.md) |
| `paos` CLI usage | [User manual](docs/en/02-user-manual.md) |
| Build a Node, compose a Skill and test it locally | [Skill ecosystem guide](docs/user_development_guide/skill_ecosystem/README.md) |
| Skill development and robot integration (Physical Execution Layer) | [Physical Execution guide (formerly TrackB)](docs/user_development_guide/track_b/README.md) |
| Physical Execution Layer API specification | [Forge Tool API](docs/forge/README.md) |
| Replace the arm in robot-control-sim | [Piper X demo](docs/user_development_guide/PIPER_X_DEMO.md) |
| Core development and tests | [Core developer manual](docs/en/03-developer-manual.md) |
| Benchmark results and evaluation context | [Benchmark docs](docs/benchmarks.md) |
| Release notes, preview limits, and v1.x usage | [Release notes](docs/releases.md) · [CHANGELOG](CHANGELOG.md) |
| Full documentation index | [Documentation index](docs/README.md) |

## 9. Contributing

Pull requests are welcome across both the Agentic Orchestration Layer (`agent_host`, `agent_core`, `agent_model`, TUI) and the Physical Execution Layer (Forge Tool API, Dora Nodes, Skill packaging, and robot or simulator integration). See the [contribution guide](CONTRIBUTING.md) for local workflows, review guidelines, and resource registration.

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

## 10. Citation and acknowledgements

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
