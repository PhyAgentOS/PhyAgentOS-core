<div align="center">
  <img src="docs/imgs/logo_en.png" alt="PhyAgentOS" width="460">
  <h3>Forge Core and Skill Runtime for Physical Agents</h3>
  <p>
    <a href="https://arxiv.org/abs/2607.16636">Technical Report</a> ·
    <a href="https://phy-agent-os.net/">Website</a> ·
    <a href="docs/README.md">Documentation</a> ·
    <a href="https://discord.gg/YJztZ4wUM">Discord</a>
  </p>
  <p>
    <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-4264ce" alt="MIT License"></a>
    <img src="https://img.shields.io/badge/Python-3.11%2B-4264ce?logo=python&amp;logoColor=white" alt="Python 3.11 or newer">
    <a href="CHANGELOG.md"><img src="https://img.shields.io/badge/Release-v1.2.0-4264ce" alt="Release v1.2.0"></a>
    <a href="https://github.com/PhyAgentOS/PhyAgentOS-core/stargazers"><img src="https://img.shields.io/github/stars/PhyAgentOS/PhyAgentOS-core?style=flat&amp;color=4264ce" alt="GitHub stars"></a>
  </p>
  <p><a href="README.md">English</a> · <a href="README_zh.md">简体中文</a></p>
  <p>
    <a href="#what">What</a> ·
    <a href="#quick-start">Install</a> ·
    <a href="#quickstart-examples">Examples</a> ·
    <a href="#documentation">Documentation</a>
  </p>
</div>

---

<a id="what"></a>
## What is PhyAgentOS?

**PhyAgentOS is Forge infrastructure for embodied agents.** It manages versioned Forge Skills,
locked Node artifacts, Dora runtime profiles, and the Gateway Tool API. Cognitive planning and
model access live in a separate agent host, such as the built-in PAOS Agent, which calls Forge tools over
the Tool API.

This repository ships the `paos` CLI for Skill and Node lifecycle management, the Python Forge
Tool API client, and the Skill Runtime. It does not embed an agent loop, model providers, chat
channels, or a message gateway.

| Capability | What it provides |
| --- | --- |
| **Verified Skill installation** | Bundles are installed from a Resource Registry, static index, or local archive after SHA-256, size, manifest, and Node-lock verification. |
| **Managed Runtime** | One explicitly started Skill profile owns the Dora dataflow and the Gateway URL used by the agent host. |
| **Locked Nodes** | Independently versioned Node archives install and verify against the exact digest in the Skill lock. |
| **Forge Tool API client** | Discovery, context, Query, Action, and Session calls share one HTTP contract and explicit invocation identities. |

<a id="quick-start"></a>
## Install and configure

**Prerequisites:** Python 3.11 or 3.12, Git, and Dora CLI v0.4.1 (`dora-message` v0.7.0) when you
start a managed Skill profile.

```bash
git clone https://github.com/PhyAgentOS/PhyAgentOS-core.git
cd PhyAgentOS-core
python -m venv .venv
source .venv/bin/activate
bash scripts/build_agent_core.sh  # source build: requires Node.js 24 and npm
python -m pip install -e .
```

On Windows PowerShell, replace the activation command with `.venv\Scripts\Activate.ps1`.

The wheel includes the Agent worker. `paos agent` runs it with Node.js; see the [Core build instructions](PhyAgentOS/agent_core/README.md) for source installs.

### Configure the Agent model

Run `paos setup`, or run `paos agent` interactively when no model credentials are available. The setup asks for an OpenAI-compatible provider (DeepSeek, OpenAI, OpenRouter, or a custom endpoint), then the model and API key. API keys are stored in `~/.PhyAgentOS/agent/auth.json` with mode `0600`; you can also select the `env` method and keep the key in an environment variable.

`paos agent -m` never prompts. It exits with an error when credentials are missing, so scripts should run `paos setup` first or set the provider's environment variable.

In `~/.PhyAgentOS/config.json`, point `resourceRegistry.url` at a Registry that serves your Skills, or set
`PAOS_RESOURCE_REGISTRY_URL` for one shell:

```bash
export PAOS_RESOURCE_REGISTRY_URL=https://paos-resource-platform.dev.x-era.com
```

```json
{
  "resourceRegistry": {
    "url": "https://paos-resource-platform.dev.x-era.com"
  }
}
```

<a id="skill-usage"></a>
## Manage Skills

```bash
paos skill search <skill-name>
paos skill install <skill-name>
paos skill inspect <skill-name>
paos skill list

paos skill start <skill-name> --profile <profile>
paos skill status <skill-name>
paos skill logs <skill-name>
paos skill stop <skill-name>
```

Install from a local bundle or static index when needed:

```bash
paos skill install /path/to/<skill-name>-<version>.tar.gz --local
paos skill install <skill-name> --index /path/to/index.json
```

Install and verify a Node archive that is locked by an installed Skill:

```bash
paos forge-node install <skill-name> <node-id>
paos forge-node install <skill-name> <node-id> --archive /path/to/<node>.tar.gz
paos forge-node verify <skill-name> <node-id>
```

`paos skill start` checks the Dora CLI, starts local Dora services when needed, launches the named
profile, and waits for Gateway `/tools` and every required Tool context. The active Skill manifest
is the only source of the Gateway URL. Use `paos skill status` and `paos skill logs` to inspect a
Runtime after a restart; stop it with `paos skill stop`.

Concrete Forge Skills, Nodes, models, and simulation assets are distributed separately. This
repository does not bundle them.

<a id="quickstart-examples"></a>
## Examples

| Platform | Coverage | Guide |
| --- | --- | --- |
| Piper MuJoCo simulation | Dora and Skill setup, joint/Cartesian control, and shutdown recovery | [MuJoCo Quickstart](docs/quickstart-mujoco.md) |
| Piper robot arm | Skill installation, CAN setup, hardware startup, and tool readiness | [Piper quickstart (Chinese)](example/quickstart/piper-quickstart.md) |
| LIBERO-10 simulation benchmark | Skill/Node installation, π0.5 weights, model API setup, and a 50-episode run | [LIBERO quickstart (Chinese)](example/quickstart/libero-quickstart.md) |
| Begin from a simulation | Install an upstream Skill, build a derived profile, and run a recorder Node | [Beginner simulation](example/beginner-simulation/README.md) |

<a id="documentation"></a>
## Documentation

| I want to… | Start here |
| --- | --- |
| Resolve downloads, configuration, or runtime recovery questions | [FAQ](docs/FAQ.md) |
| Install and run the `paos` CLI | [User manual](docs/en/02-user-manual.md) |
| Build a Skill or connect an environment | [TrackB development guide](docs/user_development_guide/track_b/README.md) |
| Understand the Physical Execution API | [Forge Tool API](docs/forge/README.md) |
| Extend robot-control-sim to another arm | [Piper X development demo](docs/user_development_guide/PIPER_X_DEMO.md) |
| Develop and test Core | [Core developer manual](docs/en/03-developer-manual.md) |
| Inspect benchmark results and evaluation context | [Benchmark documentation](docs/benchmarks.md) |
| Browse all documentation | [Documentation index](docs/README.md) |

## Contributing & community

Contribute TrackB Nodes, package Skills, or connect a robot or simulator. The guide covers local
development, source review, and maintainer-led resource registration.
[Contribution guide](CONTRIBUTING.md)

<details>
<summary>Development checks</summary>

```bash
python -m pip install -e ".[dev]"
pytest
ruff check PhyAgentOS tests
python -m compileall -q PhyAgentOS tests
```

</details>

[Discord](https://discord.gg/YJztZ4wUM) · [X](https://x.com/phyagentos) · [Bilibili](https://space.bilibili.com/3546880296355920) · [LinkedIn](https://www.linkedin.com/in/phyagent-os-252372401/) · [Xiaohongshu](https://www.xiaohongshu.com/user/profile/673d83e3000000001c01a183)

## Citation & acknowledgements

If PhyAgentOS helps your research, please cite our [technical report](https://arxiv.org/abs/2607.16636).

```bibtex
@article{liu2026phyagentos,
  title={PhyAgentOS: A Self-Evolving Operating System for Embodied Agents with Decoupled Cognitive Planning and Physical Execution},
  author={Liu, Yang and Chen, Weixing and Song, Xinshuai and Pu, Tao and Mo, Siwen and Bai, Yongjie and Chen, Zihao and Sun, Qianran and Zhong, Liruo and Shen, Ying and others},
  journal={arXiv preprint arXiv:2607.16636},
  year={2026}
}
```

Thanks to the maintainers of MuJoCo, ROS, the open benchmark suites, and every contributor to PhyAgentOS.

---

<div align="center">
  <p>Jointly developed by <b>Sun Yat-sen University HCP Lab</b>, <b>Peng Cheng Laboratory</b>, and <b>X-Era Lab</b>.</p>
  <img src="docs/imgs/HCP.jpg" alt="HCP Lab" height="64">&nbsp;&nbsp;
  <img src="docs/imgs/Pengcheng.png" alt="Peng Cheng Laboratory" height="64">&nbsp;&nbsp;
  <img src="docs/imgs/logo-xera-mark.png" alt="X-Era Lab" height="64">
  <p><sub>MIT License · Copyright © 2025–2026 PhyAgentOS</sub></p>
</div>
