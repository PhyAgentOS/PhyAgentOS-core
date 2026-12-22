# Forge Tool API 接入契约

[English](README.md) · [文档索引](../README_zh.md)

> 适用于 PhyAgentOS 1.2.0。

This is the canonical reference for public Tool API routes, identities and invocation/task semantics. Node-side messages and dataflow belong to [TrackB protocols](../user_development_guide/track_b/PROTOCOLS_zh.md). Task aggregation, evidence, and semantic verification belong to the agent host; this core provides the Tool API client and Skill Runtime.

## 1. 执行边界

```text
绑定 AgentTask 的调用 / 诊断 Query
        → ForgeToolClient
        → Gateway /tools → ToolInvocation → ToolEndpoint
        → Dora 与机器人节点
```

PAOS 支持 Query、Action 与 Session。AgentTask 聚合用户目标，但 Gateway 仍是物理执行所有者。
诊断 Query 可以不创建任务；Action 与 task-owned Session 必须使用冻结的 AgentTask binding。
所选 Endpoint operation 执行 `max_concurrency`；PAOS 不增加跨 Tool Resource/Control lease。

## 2. Tool 发现与 context

```text
GET /tools
GET /tools/{tool_id}
GET /tools/{tool_id}/context
```

ToolSpec 声明稳定 identity、implementation/Endpoint binding、operation、`query|action|session`
semantics、严格 input/output schema、readiness 与 robot frame profile。调用前实时读取 context，
调用方不能猜测 frame、unit、readiness 或 binding。

## 3. Query 契约

`forge_tool_query` 读取配置 ToolSpec，确认 `semantics=query`，再调用：

```text
POST /tools/{endpoint_id}/{operation}:invoke
Content-Type: application/json

{
  "arguments": {},
  "caller_id": "paos:<task-or-diagnostic-identity>",
  "timeout_ms": 10000
}
```

成功响应为 HTTP 200 和 `{ "ok": true, "data": { ... } }`。caller ID 由 PAOS 生成。绑定 Query 在 active
PlanRevision 下创建终态 PAOS ToolExecutionRecord；无任务 Query 返回相同 Gateway data，但不
进行任务归因。

## 4. Action 契约

Admission：

```text
POST /tools/{tool_id}:invoke
→ HTTP 202
→ data.invocation_id + data.attempt_id
```

Reconciliation：

```text
GET  /invocations/{invocation_id}
GET  /invocations/{invocation_id}/result
POST /invocations/{invocation_id}/cancel
```

Result HTTP 202 表示 pending。Cancel HTTP 200/202 表示取消请求已处理或接受，不证明停止。

Query 和 Action 可省略顶层参数 `timeout_ms`，使用 Gateway 默认值。该参数受
`tools.invoke_timeout_ms` 限制，无法延长 Host 的观察时间。若 Gateway 1.1.4 明确返回
HTTP 400 提示该参数超限，且未分配调用或尝试编号，PAOS 将该次请求记为派发前拒绝
（`failed`、`rejected_before_dispatch=true`）。可在原任务内省略该参数或调低到上限以内
重新提交。Action 仍须通过审批。

PAOS 在提交前记录动作意图和 caller ID。启动 Action 或 Session 时，如果等待连接或建立连接失败，
且请求体尚未交给传输层，PAOS 会记录 `failed` 和 `rejected_before_dispatch=true`。
可在原任务内重试，也可取消任务。请求体交给传输层后发生超时或传输错误，会留下 `unknown` 记录。
本地任务可以按失败结算，但 PAOS 仍会保留远端引用，在同一 Runtime 实例上阻止创建新任务。

- 有 `invocation_id` 时，在原会话查询或请求取消原调用。若状态只返回 `completed`，
  PAOS 会读取 `/result` 确认结果。恢复过程只发送 GET 请求。
- 没有编号时，PAOS 无法查询原调用，也不会自动重发。请操作员核实设备状态，
  再决定是否停用原 Runtime 并启动新实例。新实例不会改变旧调用的执行记录。

任务调用会核对冻结的 Runtime 和当前 Gateway 身份。强制停止时，如果无法确认 Gateway
身份，PAOS 会跳过远端取消与停止请求并记入审计日志，继续清理本地进程。
本地进程退出不能证明远端动作已经停止。

## 5. Session 契约

`semantics=session` 的 Tool 通过同一 invoke route 接纳，返回 HTTP 202 与 invocation ID。
Status/result 使用通用 `/invocations/{id}` routes；有所有权的 Session 通过
`POST /invocations/{id}/stop` 停止。

PAOS 将 Session ownership 记为 `task`、`shared` 或 `runtime`。Task 只能停止自己拥有的
Session；shared Session 可跨 task finalize 存续；runtime-owned Session 由 Agent 外部管理。
非终态 task-owned Session 阻止 finalize，Runtime stop 也会计入全部活动 Session。

## 6. 宿主 tools

| Tool | 契约 |
|:-----|:-----|
| `forge_tool_context` | 读取 ToolSpec 与实时 context。 |
| `forge_tool_query` | 调用同步 Query，可作无任务诊断或绑定 `task_id`。 |
| `forge_tool_start_action` | 为绑定的 `task_id` 接纳异步 Action。 |
| `forge_tool_action_status` | 读取 invocation phase/status。 |
| `forge_tool_action_result` | 读取 pending 或终态 result。 |
| `forge_tool_cancel_action` | 请求取消，不宣称停止。 |
| `forge_tool_start_session` | 以显式 ownership 接纳绑定 Session。 |
| `forge_tool_session_status/result/stop_session` | 核对或停止有所有权的 Session。 |
| `forge_task_create` | 创建唯一活动 AgentTask 与 revision 1。 |
| `forge_task_get` | 读取 task、revisions、Tool records、evidence 与 verdict。 |
| `forge_task_begin_revision` | 在允许 recovery verdict 后追加 revision。 |
| `forge_task_finalize` | 后置采集并执行聚合任务验证。 |
| `forge_task_cancel` | 取消非终态 Action，并停止 task-owned Session。 |

无 Runtime 时仍提供诊断 context tool；受治理 tools 要求恰好一个健康活动 Skill Runtime。
宿主侧的通用 tool 不属于本契约。

## 7. Binding、Identity 与关联

`activate_skill` 读取已安装工作流并预览当前 Runtime。创建 task 时重新校验 candidate，冻结
Skill 名称/版本、manifest 与工作流 hash、profile、Runtime instance、Gateway identity、所需
ToolSpec hash 与 Node artifact ID。每次执行都复核 allowlist、semantics、readiness、ToolSpec hash
和 Runtime identity。

| Identity | 所有者 | 含义 |
|:---------|:-------|:-----|
| `task_id` | PAOS | 稳定任务聚合 |
| `revision_id` | PAOS | 不可变规划世代 |
| `binding_id` | PAOS | 不可变 Skill/Runtime/ToolSpec 快照 |
| `record_id` | PAOS | 绑定 Query、Action 或 Session record |
| `caller_id` | PAOS | admission 前持久化的幂等/关联身份 |
| `invocation_id` | Gateway | 异步 Action 或 Session 生命周期 |
| `attempt_id` | Gateway | 执行 attempt |

关联必须显式保存；这些 ID 不是别名，也不能相互派生。

## 8. 宿主任务模型

同一工作区同时允许一个非终态 AgentTask。任务使用 SQLite 记录所属会话、Runtime 实例和执行状态。
中断时，Host 会先取消任务拥有的 Action，再按启动顺序的逆序停止任务拥有的 Session。
首次取消时，Host 核实 Runtime 和 Gateway 身份后直接发送停止请求，再轮询目标状态。
共享 Session 仍由其所有者管理。只有收到远端终态证据后，才继续停止上游服务。
取消中的任务在最后一项确认后自动结算。普通对账不会自动结束仍在执行的任务。

以 PAMM 为例，先启动 `pamm.policy`，再启动 `pamm.benchmark.run`，两者均使用
`ownership="task"`。正常完成时先取评测终态和 `result_file`，再停 policy 并调用
`forge_task_finalize`。中断时先请求停止 benchmark，等待当前 episode 结束后才会请求停止 policy。
同一会话可再次调用 `forge_task_cancel` 继续清理。不要重新提交原评测。
若进程在收到停止回执前退出，显式取消会先核对 Runtime、Gateway 和目标调用的状态。
只有目标仍在执行且没有停止回执时，才会再次请求停止。普通对账只查询远端状态。
若任务已结束但本地绑定释放失败，排除文件系统故障后可重复清理。

- Agent 运行或等待审批期间也可以输入 `/cancel` 或 `/pause`。`/cancel` 清理当前任务并保留对话。
  `/exit`、Ctrl+C 以及 SDK 的 `abort()`、`close()` 请求清理。
- 要保留远端工作，用 `/pause` 或 SDK 的 `await host.pause()`，再以原会话 ID 恢复。
- CLI 清理默认等待 60 秒，SDK 的 `cleanup_timeout_s` 默认 5 秒。超时后保留未确认记录。
  CLI 会显示恢复命令，SDK 可检查 `host.cleanup_warning`。

原会话不可用时，在终端运行以下命令。第一条只向 Gateway 发 GET，列出任务并更新本地记录。
第二条需要人工确认任务 ID，可重复运行以继续等待或推进到下一个 Session。

```bash
paos skill reconcile pamm
paos skill reconcile pamm --cancel-task <task-id> --wait-seconds 120
```

若没有远端编号，先独立核实设备和任务状态。仅在原 Runtime 已停止或已替换后，
操作员才可确认执行 `paos skill reconcile pamm --retire-task <task-id>`，将旧任务在本地记为失败。
该命令保留执行记录，无法证明设备已停止。

### 旧版 Skill 的文件工具

CLI 与 Python SDK 均读取 `agentHost.codingTools`，默认开启。关闭后新旧工具名同时不可用。
读取评测结果可调用 `read({"path": "<result_file>"})`，优先用绝对路径。
单行 JSON 超过 50 KiB 时可使用 `read_file`。单行连同行号超过 128,000 字符会明确报错。
相对路径以 Agent 工作目录为基准。旧名调用也经过 Host 的授权与审计。

| 旧工具 | 当前接口 |
|---|---|
| `read_file` | 保留 `path`、`offset`、`limit`，返回带行号的文本，默认 2,000 行 |
| `write_file` | `write`，保留 `path`、`content` |
| `edit_file` | `edit`，转换 `old_text`、`new_text`，支持 `replace_all` |
| `list_dir` | `ls`，转换 `max_entries`，递归时使用 `find` |
| `exec` | `bash`，支持 `working_dir` 和以秒为单位的 `timeout` |

## 9. Evidence 与 verification

普通机器人工作流在第一次绑定 Action 前进行 best-effort 采集；`forge_task_finalize` 在
task-owned Action/Session 达到记账终态后采集后置证据，不是每个 Action 后分别采集。Evidence
artifact 包含 source、phase、sequence、timestamp、media metadata、size、SHA-256 与工作区相对
reference。采集错误会显式记录。Verifier 接收任务上下文前，会检查 bundle 身份、质量、采集时间
窗口、policy 要求以及保留 artifact 字节。

`forge_task_finalize` 聚合全部绑定 Tool facts，并应用任务契约：

- `off`：执行派生结果；
- `audit`：记录 semantic verdict，保留执行派生结果；
- `enforce`：semantic verdict 决定成功并 fail closed；
- `recovery`：enforce 语义加有预算 `replan_required`。

Forge ToolResult 与 events 对执行负责；PAOS verifier 只判断用户任务是否完成。
它的上下文包含冻结的 Skill binding、PlanRevision、ToolExecutionRecord、Gateway 终态结果、
before/after evidence 和作用域建议 Lesson。

## 10. Experience 与 evolution

终态 AgentTask 转换为唯一去敏 episode，引用冻结的 Skill binding 与版本、PlanRevision verdict、
ToolInvocation/attempt fingerprint 和 evidence，但不会把原始 output、凭据、endpoint 或物理参数
写入学习内容。

Lesson 与 failure cluster 按绑定 Skill 版本限定。Evolution fail-open，不改变 Gateway facts、
AgentTask terminal state 或 verification attempt。

## 11. Skill Runtime 与分发

Skill Runtime 安装并管理 manifest v2 Bundle。安装要求安全 contained path、有界解包、SHA-256
文件清单、严格 manifest、staging、原子替换与 rollback。每个 Node lock 固定 artifact ID、版本、
平台、架构、归档类型（`executable_tar_gz`：单个根目录 executable；`directory_tar_gz`：仅含一个
以 entrypoint 命名的根目录，内放可执行文件及其运行时树）、entrypoint 与 SHA-256。静态 index 下载条目包含 size 与 digest；
Registry Node 下载以已验证的 Skill lock 为摘要权威，并在进入 cache 前从 Registry 元数据或直接
下载端点解析精确大小。安装始终显式触发，默认还需确认。

RuntimeManager 要求 `PATH` 中存在 Dora CLI（v0.4.1 与 `dora-message` v0.7.0 是当前 Forge
Skill 兼容基线）。
它物化摘要覆盖 dataflow 路径与 profile 文件内容的环境，并将 `PAOS_SKILL_NAME` 与
`PAOS_SKILL_VERSION` 注入 Dora 进程环境及 dataflow 占位符。

启动时先持久化 `starting`；Bundle 含可选 `start.sh` 时，要求 Bash，并在 Dora 前以
`bash <bundle>/start.sh <name> <version>` 执行且继承终端 stdio。钩子成功后，RuntimeManager
需要时启动本地 Dora 服务，再启动命名 profile，等待 Gateway `/tools` 与 manifest 全部
required Tool context，并持久化 status/log。健康活动 Runtime 提供 Skill availability；其
manifest 是 Gateway URL 的唯一来源。按 Skill 的跨进程锁拒绝重叠生命周期变更。

存在被追踪非终态 invocation、Session 或 task binding 时，正常 stop 会被拒绝。Force stop
记录 audit event，且不改变执行事实。

PhyAgentOS 源码与 Python 分发不包含具体 Forge Skill、Node、模型或仿真资源。它们仅在本地测试
或部署时独立获取。打包工具生成确定性 Skill 归档，安装器在提交前完成验证。

## 12. Conformance

接入需要覆盖 Tool discovery/context、Query response、Action/Session admission、pending/terminal
result、cancel/stop、timeout/unknown、无 POST 重试恢复、endpoint concurrency、不可变 AgentTask
binding/revisions、ownership、evidence、聚合 verification、按版本 experience、Bundle security、
事务安装、Runtime health、安全切换与 availability 传播。

Mock Gateway 测试可完成代码与契约验收；硬件/MuJoCo 验收单独记录确切 artifact digests 与环境。

## 相关文档

- [框架介绍](../zh/01-framework-introduction.md)
- [配置参考](../zh/04-forge-configuration-reference.md)
- [Bundle 与 Tool 接入参考](../user_development_guide/README_zh.md)
- [运行手册](../user_manual/README_zh.md)
