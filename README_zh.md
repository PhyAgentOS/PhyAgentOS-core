<div align="center">
  <img src="docs/imgs/logo_en.png" alt="PhyAgentOS" width="460">
  <h3>面向物理智能体的 Forge 核心与 Skill Runtime</h3>
  <p>
    <a href="https://arxiv.org/abs/2607.16636">技术报告</a> ·
    <a href="https://phy-agent-os.net/">官网</a> ·
    <a href="docs/README_zh.md">文档</a> ·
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
    <a href="#quick-start">安装配置</a> ·
    <a href="#quickstart-examples">示例</a> ·
    <a href="#documentation">文档导航</a>
  </p>
</div>

---

<a id="what"></a>
## What · PhyAgentOS 是什么？

**PhyAgentOS 是面向具身智能体的 Forge 基础设施。** 它管理版本化 Forge Skill、锁定 Node
制品、Dora Runtime profile 与 Gateway Tool API。认知规划与模型接入由独立的 Agent 宿主
（例如 PAOS 内置 Agent）负责，宿主通过 Tool API 调用 Forge 工具。

本仓库提供管理 Skill 与 Node 生命周期的 `paos` CLI、Python Forge Tool API client 与
Skill Runtime；不包含 Agent loop、模型 Provider、聊天频道或消息网关。

| 核心能力 | 提供的内容 |
| --- | --- |
| **校验后安装 Skill** | 从 Resource Registry、静态索引或本地归档安装，并校验 SHA-256、大小、manifest 与 Node lock。 |
| **托管 Runtime** | 显式启动的 Skill profile 拥有 Dora dataflow，其 manifest 是宿主使用的唯一 Gateway URL 来源。 |
| **锁定 Node** | 独立版本的 Node 归档按 Skill lock 中的精确摘要安装和验证。 |
| **Forge Tool API client** | Discovery、context、Query、Action 与 Session 共用一套 HTTP 契约和显式 invocation 身份。 |

<a id="quick-start"></a>
## 安装与配置

**准备：** Python 3.11 或 3.12、Git；启动托管 Skill profile 时还需要 Dora CLI v0.4.1
（`dora-message` v0.7.0）。

```bash
git clone https://github.com/PhyAgentOS/PhyAgentOS-core.git
cd PhyAgentOS-core
python -m venv .venv
source .venv/bin/activate
bash scripts/build_agent_core.sh  # 从源码构建需要 Node.js 24 和 npm
python -m pip install -e .
```

Windows PowerShell 请将激活命令替换为 `.venv\Scripts\Activate.ps1`。

wheel 包内已包含 Agent worker，`paos agent` 通过 Node.js 运行它。源码构建见 [Core 构建说明](PhyAgentOS/agent_core/README.md)。

### 配置 Agent 模型

首次运行 `paos agent` 时，如果缺少模型凭据，会先引导选择 OpenAI-compatible 供应商（DeepSeek、OpenAI、OpenRouter 或自定义端点），再填写模型和 API Key；也可以随时运行 `paos setup` 重新配置。API Key 保存在 `~/.PhyAgentOS/agent/auth.json`，权限为 `0600`，也可以选择从环境变量读取。

`paos agent -m` 不会交互提问，缺少凭据时会直接报错退出。脚本使用前先运行 `paos setup`，或设置对应供应商的环境变量。

在 `~/.PhyAgentOS/config.json` 中，将 `resourceRegistry.url` 指向
提供目标 Skill 的 Registry，或在当前 shell 设置 `PAOS_RESOURCE_REGISTRY_URL`：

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
## 管理 Skill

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

按需从本地归档或静态索引安装：

```bash
paos skill install /path/to/<skill-name>-<version>.tar.gz --local
paos skill install <skill-name> --index /path/to/index.json
```

安装并验证 Skill lock 指定的 Node 归档：

```bash
paos forge-node install <skill-name> <node-id>
paos forge-node install <skill-name> <node-id> --archive /path/to/<node>.tar.gz
paos forge-node verify <skill-name> <node-id>
```

`paos skill start` 会检查 Dora CLI，按需启动本地 Dora 服务，启动命名 profile，并等待
Gateway `/tools` 与全部 required Tool context。活动 Skill manifest 是 Gateway URL 的唯一
来源。重启后可用 `paos skill status` 与 `paos skill logs` 查看 Runtime，用 `paos skill stop`
停止。

具体 Forge Skill、Node、模型与仿真资源独立分发，本仓库不打包这些内容。

<a id="quickstart-examples"></a>
## 示例

| 平台 | 内容 | 指南 |
| --- | --- | --- |
| Piper MuJoCo 仿真 | Dora、Skill 安装、关节与末端控制，以及停止恢复 | [MuJoCo Quickstart](docs/quickstart-mujoco_zh.md) |
| Piper 机械臂 | Skill 安装、CAN 配置、真机启动与工具就绪验证 | [Piper 快速启动](example/quickstart/piper-quickstart.md) |
| LIBERO-10 仿真评测 | Skill/Node 安装、π0.5 权重、模型 API 配置与 50 集测评 | [LIBERO 快速启动](example/quickstart/libero-quickstart.md) |
| 从仿真入门 | 安装上游 Skill、构建派生 profile 并运行录像 Node | [新手仿真教程](example/beginner-simulation/README_zh.md) |

<a id="documentation"></a>
## 文档导航

| 我想…… | 阅读入口 |
| --- | --- |
| 资源下载、完整配置与运行恢复 | [FAQ](docs/FAQ_zh.md) |
| 安装并运行 `paos` CLI | [用户手册](docs/zh/02-user-manual.md) |
| 开发 Skill 或接入新环境 | [TrackB 开发指南](docs/user_development_guide/track_b/README_zh.md) |
| 了解 Physical Execution API | [Forge Tool API](docs/forge/README_zh.md) |
| 为 robot-control-sim 接入另一种机械臂 | [Piper X 二次开发 demo](docs/user_development_guide/PIPER_X_DEMO_zh.md) |
| 开发与测试 Core | [Core 开发者手册](docs/zh/03-developer-manual.md) |
| 查看测评结果与评测口径 | [Benchmark 文档](docs/benchmarks.md) |
| 浏览全部文档 | [文档索引](docs/README_zh.md) |

## 参与贡献与社区

欢迎通过 TrackB 开发 Node、组装 Skill 或接入机器人与仿真环境。贡献指南介绍本地开发流程、
源码评审和由维护者负责的资源登记。[贡献指南](CONTRIBUTING_zh.md)

<details>
<summary>开发检查命令</summary>

```bash
python -m pip install -e ".[dev]"
pytest
ruff check PhyAgentOS tests
python -m compileall -q PhyAgentOS tests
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

感谢 MuJoCo、ROS、各开放基准的维护者，以及所有 PhyAgentOS 贡献者。

---

<div align="center">
  <p>由 <b>中山大学 HCP 实验室</b>、<b>鹏城实验室</b> 与 <b>拓元智慧</b> 联合开发。</p>
  <img src="docs/imgs/HCP.jpg" alt="HCP Lab" height="64">&nbsp;&nbsp;
  <img src="docs/imgs/Pengcheng.png" alt="Peng Cheng Laboratory" height="64">&nbsp;&nbsp;
  <img src="docs/imgs/logo-xera-mark.png" alt="X-Era Lab" height="64">
  <p><sub>MIT License · Copyright © 2025–2026 PhyAgentOS</sub></p>
</div>
