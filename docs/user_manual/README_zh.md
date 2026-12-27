# PhyAgentOS 运行手册

[English](README.md) | [简体中文](README_zh.md)

> 版本：1.2.0

本文是 Skill 安装、Runtime 启动、核对、停止、恢复与备份的运行参考。开发请从
[贡献指南](../../CONTRIBUTING_zh.md)开始。

## 1. 运行模型

```text
Agent 宿主 → Forge Tool API client → Gateway /tools
                                      │
                                      ▼
                            ToolInvocation → ToolEndpoint → Dora → 机器人/仿真器
```

Gateway 拥有执行。PAOS 拥有 Skill 安装与已安装 Bundle profile 的显式生命周期。活动 Skill
manifest 是 Gateway URL 的唯一来源。

## 2. 上线前检查

### PAOS 主机

- 已安装 Python 3.11 或 3.12 及目标环境。
- `paos skill list` 指向预期的数据目录与配置。
- PAOS 数据路径与生命周期日志权限、磁盘空间充足。

### Skill Runtime

- Skill Bundle 元数据包含 size 与 SHA-256；每个 Node lock 有精确 SHA-256，并能解析到带大小的
  直接下载地址。
- 必需二进制可执行、资源存在、环境变量已设置。
- 已安装 Dora CLI v0.4.1 与 `dora-message` v0.7.0（当前 Forge Skill 兼容基线）并在 `PATH`
  中；`dora --version` 同时报告两个版本。安装方法见[用户手册](../zh/02-user-manual.md#托管-skill-profile-所需的-dora-cli)。
- profile 的 Gateway 地址未被非托管进程占用。

### Forge Gateway

- `GET /tools` 返回成功的对象 envelope。
- 必需 ToolSpec 与 `/tools/{tool_id}/context` 存在且 ready。
- Endpoint operation 的 `max_concurrency` 符合机器人安全并发。
- ToolSpec 语义、schema、binding 与 readiness 与已安装 Skill manifest 一致。

### 持久化

- Skill Bundle、Runtime 状态、Registry 缓存与生命周期日志位于持久存储。
- 宿主自己的任务与 artifact 数据遵循宿主的备份策略。

## 3. 启动与健康检查

对于托管 Skill profile：

```bash
paos skill inspect <skill-name>
paos skill start <skill-name> --profile <profile>
paos skill status <skill-name>
```

`paos skill start` 会运行 `dora check`，并在本地 coordinator 与 daemon 未就绪时执行
`dora up`；无需单独启动。启动后 `dora check` 应成功。

健康 Runtime 状态要求持久化为 `running`、命名 Dora flow 存活、Gateway `/tools` 可用，并且
所选 profile 的 `required_tools` 覆盖（缺省时为 manifest 级 `required_tools`）解析出的全部
Tool context ready。使用 `paos skill logs <name>` 查看生命周期与 Dora 启动日志。启动其他
profile 前先停止当前活动 Runtime。

宿主只使用该托管活动 Runtime 的 Gateway 身份与 URL。

## 4. 任务监控

宿主任务身份与 Gateway 身份分开：

| 身份 | 所有者 | 用途 |
|:-----|:-------|:-----|
| `tool_id` / `endpoint_id` | Gateway | Tool 与实现 Endpoint |
| `invocation_id` | Gateway | 一次异步 Action 或 Session 生命周期 |
| `attempt_id` | Gateway | 一次执行 attempt |
| 宿主 task/revision ID | 宿主 | 宿主侧聚合与验证 |

使用任务绑定的 Action 或 Session status/result 路由获取执行事实。结果端点可能返回 HTTP 202
表示 pending。

## 5. 取消与停止

单个 Action 请求取消后，继续核对 status/result。宿主拥有的全部 Action 通过宿主统一请求
取消，并逐个核对 invocation。通过 Session stop 路由停止 task-owned Session；shared 与
runtime-owned Session 保持各自生命周期。

不得把 `requested`、`accepted`、timeout 或 `unknown` 当作物理停止的证明。效果核对完成前
不要重试运动。

只有被追踪的 invocation 与 Session 都为终态后，才停止托管 Runtime：

```bash
paos skill stop <skill-name>
```

`--force` 仅用于操作者已独立评估物理系统的情况。停止托管 Dora flow 前，它会为被追踪的
Action 与 Session 做 best-effort cancel/stop 请求，并把每个请求与未决引用写入 Runtime
audit。受理不证明终止，Gateway invocation 结果不会被改写。

## 6. 正常停机

1. 停止接纳新的宿主任务。
2. 核对每个 Action/Session invocation。
3. 终结或取消宿主任务。
4. 停止 Skill Runtime profile。
5. 仅在没有其他 profile 使用时停止共享基础设施。

## 7. 异常重启

PAOS 重启后，按持久化的 `invocation_id` 逐个查询 Gateway status/result，并更新宿主记录。
不要依据本地意图重建或重新提交 Action 或 Session。Gateway 无法解析某个 invocation 时，把
效果视为 unknown，并升级为物理状态检查。

`paos skill status <name>` 会核对 Runtime 状态与 Dora、Gateway 健康；当 flow 或 Tool context
不可用时，可将持久化的 starting/running 状态转为 failed。排除上一 flow 问题后再重启。

## 8. 备份与磁盘管理

PAOS 停止后备份 Runtime 与 Skill 目录：

```text
~/.PhyAgentOS/skills/
~/.PhyAgentOS/run/skills/
~/.PhyAgentOS/logs/skills/
~/.PhyAgentOS/forge_runtime/
~/.PhyAgentOS/config.json
```

已安装 Bundle/Node manifest、宿主任务记录与 artifact 按部署策略另行保留。

## 9. 故障分层

| 层级 | 典型现象 | 首要动作 |
|:-----|:---------|:---------|
| Registry/安装 | 摘要、大小、manifest 或 lock 失败 | 修正签名元数据或制品；不要绕过校验。 |
| Runtime | Dora flow 或 Gateway 健康不可用 | 检查 `paos skill status` 与 `paos skill logs`。 |
| Tool context | Tool 缺失、未绑定或未就绪 | 检查 ToolSpec、Endpoint、frame 与所需 profile。 |
| Admission | HTTP/契约失败 | 保留返回的 invocation ID，确认 Gateway 是否已受理。 |
| 执行 | pending、failed、cancelled 或 unknown | 使用同一 invocation ID 核对；不确定时检查物理状态。 |

## 10. 运行验收清单

- [ ] 包与 runtime 版本报告 1.2.0。
- [ ] 所需 Skill Bundle 与全部 Node 制品验证通过。
- [ ] 托管 Runtime ready，全部 Tool context 健康。
- [ ] 诊断 Query 与 Action/Session 使用同一 Gateway Tool API。
- [ ] 已验证 Action/Session admission、pending、终态、cancel/stop、timeout、所有权与 unknown 行为。
- [ ] 备份包含 Skill、Runtime 状态与生命周期日志。
- [ ] 具体 Skill/硬件验收单独记录确切资源、Node 与环境。

## 后续阅读

- [用户手册](../zh/02-user-manual.md)
- [Forge Tool API 契约](../forge/README_zh.md)
