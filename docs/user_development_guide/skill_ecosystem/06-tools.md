# 06 · Gateway and Tools

[English](06-tools.md) | [简体中文](06-tools_zh.md) · [Skill ecosystem guide](README.md)

The Gateway maps a public Tool to a Node Endpoint. The ToolSpec describes arguments and lifecycle, the Endpoint implements the operation and Dora transports messages. This chapter follows the [Core v1.2.0 Tool API](../../forge/README.md).

## Choose invocation semantics

| Semantics | Suitable for | Completion |
| --- | --- | --- |
| `query` | Reading state, describing tasks, computing distance | Synchronous result. Verify status and outputs |
| `action` | Moving to a pose or opening a gripper | Track the admitted operation until its result. Cancellation is available |
| `session` | Persistent model services or ongoing evaluation | Track ownership, monitor progress and close or stop according to the lifecycle |

Core allows standalone diagnostic Queries. Actions and task-owned Sessions bind to an AgentTask. The binding captures the Skill, runtime and Tool definitions used for attribution.

## Wire a Tool

Read [gateway.yaml](../../../example/planar-distance/skill/profiles/cpu/gateway.yaml), [dataflow.yaml](../../../example/planar-distance/skill/profiles/cpu/dataflow.yaml) and [provider.py](../../../example/planar-distance/node/provider.py) together.

1. In the provider's `ToolEndpointDescriptor` declare `endpoint_id=geometry.planar`, operation `distance`, semantics `query` and maximum concurrency 1.
2. In `tools.providers` set the Gateway-side IDs `input_id=geometry_in` and `output_id=geometry_out`. In `tools.specs` map `geometry.distance` to the same Endpoint and operation. Supply input and output schemas, readiness requirements and `implementation_id`.
3. Connect both directions. Gateway output `geometry_out` feeds the provider's `tool_in`. The provider's `tool_out` feeds the Gateway input `geometry_in`.
4. Generate an instance ID at startup, register with the Gateway and match the response by request ID. The example renews at one third of the lease duration, every 5 seconds for a 15-second lease.
5. Include `geometry.distance` in the effective `required_tools`. Core checks its context during startup. Declare image and proprioception readiness for operations that depend on those streams.

## Verify a read-only Query over HTTP

Start the [example](../../../example/planar-distance/README.md), then run the following diagnostic requests on the same host.

```bash
base=http://127.0.0.1:19853
curl -fsS "$base/tools"
curl -fsS "$base/tools/geometry.distance/context"
curl -fsS -X POST "$base/tools/geometry.planar/distance:invoke" \
  -H 'Content-Type: application/json' \
  -d '{"arguments":{"dx_m":3,"dy_m":4},"caller_id":"local-distance-check","timeout_ms":5000}'
```

Resolve `endpoint_id` and `operation` from the Tool list using `tool_id`. Read `data.ready` from the context. The Query route uses the Endpoint and operation. The relevant response fields are shown below.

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

The distance is at `data.response.result.outputs.distance_m`. Core generates `caller_id` for its requests. The Agent can use `forge_tool_context` and `forge_tool_query` to perform this lookup and invocation.

## Track Actions and Sessions

Use Core Tools for task execution. These Gateway routes describe the underlying lifecycle. Save the AgentTask ID, invocation ID and attempt ID from admission. Track separate requests individually.

| Operation | Route | What to check |
| --- | --- | --- |
| Start | `POST /tools/{tool_id}:invoke` | HTTP 202 indicates admission. Save `invocation_id` |
| Status | `GET /invocations/{id}` | Read phase and progress |
| Result | `GET /invocations/{id}/result` | HTTP 202 means pending. Verify the terminal result once available |
| Cancel Action | `POST /invocations/{id}/cancel` | Follow the acknowledgment with a terminal-state and device check |
| Stop Session | `POST /invocations/{id}/stop` | The owner requests shutdown and confirms cleanup |

A `task` Session belongs to its task. A `shared` Session can outlive a task and a `runtime` Session is managed externally. Reconcile in-flight actions and task-owned sessions before using `forge_task_finalize` to verify the goal and evidence.

After a timeout the physical effect is unknown. Pause further commands, look up status and results using persisted IDs and compare them with fresh observations. When an invocation ID is missing, preserve the request record for manual reconciliation. Use device feedback and task postconditions to decide the next step.

Next, write the [Skill manifest and workflow](07-skill.md).
