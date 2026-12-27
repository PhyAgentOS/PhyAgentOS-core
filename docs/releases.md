# Release Notes, News, and v1.x Usage

[English](releases.md) · [简体中文](releases_zh.md) · [Back to README](../README.md) · [Full Changelog](../CHANGELOG.md)

This page collects the status and known gaps of the `v2.0.0` preview, earlier news and release highlights previously shown in the README, and instructions for staying on the stable `v1.2.0` line. For the full itemized history, see [CHANGELOG.md](../CHANGELOG.md).

## 1. Current Release: v2.0.0 Preview (`v2.0.0.pre1`)

`v2.0.0.pre1` is a preview release of the new architecture and is **not yet a stable release**. It validates the split between the Agentic Orchestration Layer and the Physical Execution Layer alongside the Skill Hub ecosystem. The package version in `pyproject.toml` currently remains `1.2.0.post4` and will be bumped to `v2.0.0` at GA.

Key shifts in this preview:
- Removed the legacy chat-channel and bus stack (`channels/`, `bus/`, `cron/`, `heartbeat/`) and split the upper layer into a Python Host, an isolated Node.js/TypeScript Core worker (over JSONL stdio), and a Model adapter package.
- Centered the ecosystem around Skill Hub across five categories: reasoning and planning, simulation and data collection, model training and evaluation, control and tool use, and real-world applications.
- Added terminal human approval, task binding, and interrupted-task recovery while keeping `paos skill` and `paos forge-node` usable standalone.

### Known Gaps and Limitations

If you are deploying for production, reproducing earlier papers, or relying on v1.x workflows, note the following:

- **Not a GA release**: CLI flags, config fields, and internal protocols may still change before `v2.0.0`.
- **RSI and experience promotion are not yet ported**: the legacy recursive self-improvement loop, Lesson promotion, and parts of the `interaction` workflow have not been restored in the new built-in Agent yet. Current work focuses on orchestration reliability and execution boundaries.
- **No built-in IM channels or scheduler**: `channels/`, `bus/`, `cron/`, and `heartbeat/` have been removed. Only local terminal CLI / TUI interaction is included.
- **Documentation is still being updated**: `CONTRIBUTING*.md` and several manuals under `docs/` still describe `v1.2.0` commands and labels (such as `paos onboard`, `paos provider`, `paos skill reconcile`, and `TrackB`).
- **Approval and local-tool boundaries**: non-interactive runs such as `paos agent -m` have no approval prompt and deny Skill install/start/stop and Action/Session launches. Local coding tools run by default without per-call approval prompts (logged to a local audit file).
- **Image context cost and malformed-image handling**: frequent image reads in pure VLM loops increase uncached input tokens. A corrupted PNG read back into conversation history can cause subsequent model requests to fail with HTTP 400 until image decoding validation is added.
- **Preliminary benchmarks**: LIBERO-Spatial currently covers a single 30-episode 5-scheme run. Additional repeats and benchmarks are planned before `v2.0.0`.

## 2. About the v1.x Line and How to Use It

`v1.2.0` (2026-11-22) is the latest stable release in the `v1.x` line. It provides the legacy monolithic agent, `paos onboard`, `paos provider`, `paos skill reconcile`, and DeepSeek Harness plugin support (`@x-era/dsh-forge`). Use `v1.2.0` if you need stable reproduction or any of those workflows.

### Option 1: Install from PyPI

```bash
python -m venv .venv
source .venv/bin/activate          # Windows PowerShell: .venv\Scripts\Activate.ps1
python -m pip install "PhyAgentOS-ai==1.2.0"
paos onboard
```

### Option 2: Clone the `v1.2.0` Git tag

```bash
git clone --branch v1.2.0 https://github.com/PhyAgentOS/PhyAgentOS-core.git
cd PhyAgentOS-core
python -m venv .venv
source .venv/bin/activate          # Windows PowerShell: .venv\Scripts\Activate.ps1
python -m pip install -e .
paos onboard
```

Configure a model with `paos provider configure <provider>`, then check status with `paos status` and start the legacy agent with `paos agent`.

### Option 3: Use with the DeepSeek Harness (DSH) plugin

With Node.js 24.9 or newer, run Forge Skills directly inside the DSH Web interface (see [PhyAgentOS-DSH-Plugin](https://github.com/PhyAgentOS/PhyAgentOS-DSH-Plugin)):

```bash
npm install --global @deepseek-ai/dsh@0.2.2-rc.1
dsh plugin --profile web add @x-era/dsh-forge
dsh web
```

### Key differences when moving from v1.x to v2.0

| Area | v1.2.0 | v2.0.0 preview |
| --- | --- | --- |
| Setup & model config | `paos onboard`, `paos provider configure/use` | `paos setup`, saved under `agentHost.model` |
| Runtime prerequisites | Python 3.11/3.12 | Running `paos agent` also requires Node.js >= 22.19.0 (`paos skill` does not) |
| Config schema | Accepts legacy fields | Strict new schema (rejects top-level `runtime`, `forge.gatewayUrl`, etc.) |
| Task recovery | `paos skill reconcile <skill>` | Host task binding, `/pause`, `/cancel`, and `paos agent -c <id>` |

## 3. Earlier News and Release Highlights

See [CHANGELOG.md](../CHANGELOG.md) for full entries and comparisons.

### News

- **2026-10 · GOSIM Shenzhen 2026 Spotlight**: PhyAgentOS was selected for the official Spotlight and presented in the Open Source Robotics track, demonstrating planning, execution, and verification workflows live. [Read more](news/gosim-shenzhen-2026.md)

### Release Highlights

- **[v1.2.0](../CHANGELOG.md#v120---2026-11-22) (2026-11-22)**: DeepSeek Harness integration (`@x-era/dsh-forge` 0.2.0), 18 policy profiles across RoboTwin 2.0 (5), LIBERO (11), and CALVIN (2) in the public Registry plus the RoboDojo π0.5 developer package, `paos skill reconcile`, chunked conversation archival, and automated PyPI releases. [Benchmark Skills](benchmarks.md#benchmark-skills) · [Beginner simulation](../example/beginner-simulation/README.md) · [Compare with v1.1.1](https://github.com/PhyAgentOS/PhyAgentOS-core/compare/v1.1.1...v1.2.0)
- **[v1.1.1](../CHANGELOG.md#v111---2026-10-23) (2026-10-23)**: Opper gateway, bilingual TrackB development guides, Piper X example, contribution guides, workflow/Node modification warnings, and structured pre-dispatch Action rejection handling. [Compare with v1.1.0](https://github.com/PhyAgentOS/PhyAgentOS-core/compare/v1.1.0...v1.1.1)
- **[v1.1.0](../CHANGELOG.md#v110---2026-10-09) (2026-10-09)**: Centralized provider management and OpenAI Responses API support, `directory_tar_gz` Forge Node packages, opt-in `interaction` foundation, and stricter Dora status parsing. [Compare with v1.0.0](https://github.com/PhyAgentOS/PhyAgentOS-core/compare/v1.0.0...v1.1.0)
- **[v1.0.0](../CHANGELOG.md#v100---2026-08-30) (2026-08-30)**: Initial stable release, upgrading `@whiskeysockets/baileys` to `7.0.0-rc14` for `CVE-2026-48063`.
