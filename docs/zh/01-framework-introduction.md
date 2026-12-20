# PhyAgentOS 框架介绍

[English](../en/01-framework-introduction.md) · [文档索引](../README_zh.md)

> 文档版本：1.2.0。

## 1. 定位

PhyAgentOS 是面向具身任务的 Forge 核心。它负责安装和运行版本化 Forge Skill、校验锁定的
Node 制品、管理 Dora profile，并向独立的 Agent 宿主提供 Forge Gateway Tool API。

认知规划、模型接入、任务账本与用户对话属于宿主。内置 PAOS Agent 是参考宿主；任何能够调用本文档
Tool API 的宿主都可以使用同一批 Skill。本仓库不运行 Agent loop，也不包含消息频道。

## 2. 执行边界

```text
Agent 宿主（目标、模型、任务账本）
        │  Query / Action / Session
        ▼
Forge Tool API client（本包） ──► Gateway /tools
                                      │
                                      ▼
                              ToolInvocation → ToolEndpoint
                                      │
                                      ▼
                                Dora → 机器人 / 仿真器
```

Gateway 拥有 admission 与执行。PAOS 拥有 Skill 安装、Runtime 生命周期与 Tool API client。
宿主自行决定如何记录用户任务以及结果是否语义成功。

绑定 Action 与 Session 调用会返回 `invocation_id` 与 `attempt_id`。admission 不等于完成；
取消受理、本地超时或 `unknown` 结果都不能证明物理动作已停止，也不能作为盲目重试的依据。

## 3. 身份

| 身份 | 所有者 | 含义 |
|:-----|:-------|:-----|
| `tool_id` | Gateway | ToolSpec 声明的稳定 Tool 身份。 |
| `endpoint_id` | Gateway | 一次调用选择的实现 Endpoint。 |
| `invocation_id` | Gateway | 一次异步 Action 或 Session 生命周期。 |
| `attempt_id` | Gateway | 一次执行 attempt。 |
| `skill` / `version` | PAOS | 已安装 manifest v2 Bundle 身份。 |
| `profile` | PAOS | 为 Skill 选择的命名 Dora 运行配置。 |

宿主可以增加自己的 task 或 revision 标识，但不能把它们当作 Gateway invocation 身份的别名。

## 4. Query、Action 与 Session

- `query` 同步返回数据，可作为诊断读取。
- `action` 异步执行：admission 返回 invocation，调用方继续核对 status 与 result。
- `session` 是带所有权的异步资源，status/result 使用通用 invocation 路由，停止使用 Session
  stop 路由。

所选 Endpoint operation 执行 `max_concurrency`；PAOS 不增加跨 Tool lease。ToolSpec 是
input/output schema、readiness 与机器人 frame 信息的来源。

## 5. Skill Runtime

Skill Runtime 安装并管理 manifest v2 Bundle。安装要求安全 contained path、有界解包、
SHA-256 文件清单、严格 manifest 校验、staging、原子替换与 rollback。

每个 Node lock 固定 artifact ID、版本、平台、架构、归档类型、entrypoint 与 SHA-256。
`executable_tar_gz` 只含一个根目录 executable；`directory_tar_gz` 只含一个以 entrypoint
命名的根目录，内放可执行文件及其运行时树。

托管 Runtime 要求 Dora CLI v0.4.1 与 `dora-message` v0.7.0 作为当前 Forge Skill 兼容基线。
启动时执行可选 `start.sh`，按需启动本地 Dora 服务，启动命名 profile，并等待 Gateway
`/tools` 与全部 required Tool context。健康的活动 Runtime 使其 manifest 成为 Gateway URL
的唯一来源。

## 6. Registry 与分发

Skill 与 Node 下载使用匿名 Resource Registry（`resourceRegistry.url`、
`PAOS_RESOURCE_REGISTRY_URL`）或显式 schema-v3 静态索引，只在执行明确 CLI 命令后发生。
安装提交前校验归档大小与 SHA-256、每个锁定 Node 摘要以及 manifest。

具体 Forge Skill、Node、模型与仿真资源不在本源码树或 Python 分发中，需在本地测试或部署时
独立获取。

## 7. 持久化

```text
~/.PhyAgentOS/
├── config.json
├── skills/<skill>/            已安装 manifest v2 Bundle
├── cache/                     内容寻址的 Registry 下载缓存
├── forge_runtime/             独立安装的 Node 制品
├── run/skills/<skill>.json    按 Skill 保存的 Runtime 状态
└── logs/skills/               Runtime 生命周期日志
```

Runtime 状态与生命周期日志保存在 PAOS 数据目录下。

## 8. 代码地图

| 区域 | 路径 |
|:-----|:-----|
| CLI（`paos skill`、`paos forge-node`） | `PhyAgentOS/cli/commands/` |
| Forge Tool API client | `PhyAgentOS/forge/tool_client.py` |
| Skill Runtime | `PhyAgentOS/skill_runtime/` |
| 配置 | `PhyAgentOS/config/` |
| 公共工具 | `PhyAgentOS/utils/` |

## 9. 实现范围

本核心支持 Tool discovery/context、Query、Action 与 Session 的 Tool API 传输；校验后安装与
删除 Skill；安装并验证锁定 Node；以及托管 Dora Runtime 的启动、状态、切换、核对与停止。
跨 Tool 资源 lease、隐式 Registry 下载、打包机器人资源与内嵌 Agent loop 不在实现范围内。

## 后续阅读

- [用户手册](02-user-manual.md)
- [Core 开发者手册](03-developer-manual.md)
- [Forge 配置参考](04-forge-configuration-reference.md)
- [Forge Tool API 接入契约](../forge/README_zh.md)
