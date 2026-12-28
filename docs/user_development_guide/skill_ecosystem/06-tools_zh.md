# 06 · Gateway 与工具

[English](06-tools.md) | [简体中文](06-tools_zh.md) · [Skill 生态开发指南](README_zh.md)

Gateway 将 Agent 看到的工具映射到节点端点。工具描述决定参数和生命周期，端点负责实现具体操作，Dora 负责传递消息。以下使用 [Core v1.2.0 的 Tool API](../../forge/README_zh.md)。

## 选择调用语义

| 语义 | 合适的能力 | 调用与完成方式 |
| --- | --- | --- |
| `query` | 读状态、描述任务、计算距离 | 同步返回结果，核验业务状态和输出 |
| `action` | 移动到目标位姿、开合夹爪 | 接纳后跟踪进度，等待结果，可申请取消 |
| `session` | 模型常驻服务、持续运行的评测 | 记录归属、跟踪状态，按生命周期结束或停止 |

在 Core 中，诊断 Query 可独立执行。Action 和任务拥有的 Session 绑定到 AgentTask。绑定保存本次使用的 Skill、Runtime 和工具定义，便于对执行结果进行归因。

## 将一个工具接上线

对照 [gateway.yaml](../../../example/planar-distance/skill/profiles/cpu/gateway.yaml)、[dataflow.yaml](../../../example/planar-distance/skill/profiles/cpu/dataflow.yaml) 和 [provider.py](../../../example/planar-distance/node/provider.py)。

1. 在节点的 `ToolEndpointDescriptor` 中声明 `endpoint_id=geometry.planar`，操作名 `distance`、语义 `query`、并发上限 1。
2. 在 `tools.providers` 中给端点分配 Gateway 侧的 `input_id=geometry_in`、`output_id=geometry_out`。在 `tools.specs` 中将 `geometry.distance` 映射到同一端点和操作，声明输入、输出、就绪条件和 `implementation_id`。
3. 在数据流中接通两个方向。Gateway 的 `geometry_out` 发给计算节点的 `tool_in`。计算节点的 `tool_out` 送回 Gateway 的 `geometry_in`。
4. 进程启动时生成实例 ID，注册到 Gateway，匹配注册回执的请求 ID。示例按租约时长的三分之一续租，15 秒租约对应 5 秒更新周期。
5. 将 `geometry.distance` 加入 Skill 的有效 `required_tools`。Core 在启动阶段检查其上下文。涉及图像或本体状态的能力应同时声明相应就绪要求。

## 用 HTTP 验证只读 Query

先按[快速上手](../../../example/planar-distance/README_zh.md)启动示例。在同一主机执行以下诊断请求。

```bash
base=http://127.0.0.1:19853
curl -fsS "$base/tools"
curl -fsS "$base/tools/geometry.distance/context"
curl -fsS -X POST "$base/tools/geometry.planar/distance:invoke" \
  -H 'Content-Type: application/json' \
  -d '{"arguments":{"dx_m":3,"dy_m":4},"caller_id":"local-distance-check","timeout_ms":5000}'
```

从工具列表核对 `tool_id` 对应的 `endpoint_id` 和 `operation`，从 context 读取 `data.ready`。Query 使用端点与操作组成路径。上例成功返回的关键字段如下。

```json
{
  "ok": true,
  "data": {
    "endpoint_id": "geometry.planar",
    "operation": "distance",
    "response": {
      "outcome": "completed",
      "result": {"status": "succeeded", "outputs": {"distance_m": 5.0}}
    }
  }
}
```

业务值位于 `data.response.result.outputs.distance_m`。通过 Core 使用时由 Core 生成 `caller_id`，Agent 可用 `forge_tool_context` 和 `forge_tool_query` 完成同一过程。

## 跟踪 Action 与 Session

以下为 Gateway 路由索引，任务执行通过 Core 工具发起。保存 AgentTask ID、调用 ID 以及接纳返回的尝试 ID，分开记录多次调用。

| 操作 | 路径 | 判断依据 |
| --- | --- | --- |
| 发起 | `POST /tools/{tool_id}:invoke` | HTTP 202 表示接纳，保存 `invocation_id` |
| 状态 | `GET /invocations/{id}` | 查看阶段与进度 |
| 结果 | `GET /invocations/{id}/result` | HTTP 202 表示等待中，终态查询用于核验结果 |
| 取消 Action | `POST /invocations/{id}/cancel` | 收到回执后继续核对终态与设备反馈 |
| 停止 Session | `POST /invocations/{id}/stop` | 由对应所有者执行并确认资源回收 |

Session 的 `task` 归属由该任务回收，`shared` 可跨任务存在，`runtime` 由运行环境管理。任务收尾时先对齐在途动作与所属会话，再通过 `forge_task_finalize` 核验目标和证据。

请求超时后，远端执行效果处于未知状态。暂停再次下发，按已保存的 ID 读取状态与结果，结合当前观测确认实际效果。缺少调用 ID 时保存请求记录并进入人工核对。设备反馈和任务后置条件共同决定下一步。

下一步编写 [Skill 清单与任务说明](07-skill_zh.md)。
