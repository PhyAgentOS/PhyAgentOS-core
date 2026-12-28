# 01 · Runtime architecture

[English](01-architecture.md) | [简体中文](01-architecture_zh.md) · [Skill ecosystem guide](README.md)

A Skill describes a task for the Agent, the Tools it needs and the dataflow that supplies them. A Node is a program that can be built and installed independently. Multiple Skills and profiles can share the same Node artifact.

## Follow one invocation

The Skill declares `geometry.distance`. The Agent reads the workflow and Core starts the `cpu` profile as a Dora dataflow. The provider registers the `geometry.planar` Endpoint with the Gateway. The Gateway maps the public Tool ID to the Endpoint's `distance` operation. The caller passes two offsets in metres and reads the result according to the output schema.

| Layer | What it manages | What it produces |
| --- | --- | --- |
| Application | Agent, goal and success criteria | Plan, execution records and task verdict |
| Skill | `SKILL.md`, `skill.yaml` and profiles | Instructions, dependencies and available Tools |
| Invocation | Gateway, ToolSpec and Endpoint | Validation, routing, results and invocation state |
| Dataflow | Dora instances, ports, timers and queues | Process topology and message delivery |
| Node | Device access, computation, inference or evaluation | Executable entry point and runtime resources |
| Distribution | Node archives, Skill Bundles and Registry | Artifacts resolved by version and digest |

**High-rate data** such as images, joint states and control commands travels over Dora ports. **Task requests** such as starting a policy, looking up tasks or running an evaluation go through the Gateway. An internal camera or transform Node can expose data ports alone. The Agent uses Tools to operate the composed system.

## Match names across files

| Location | Example | What uses it |
| --- | --- | --- |
| `skill.yaml → name` | `planar-distance` | Core selects this Skill for installation and startup |
| Key under `profiles` | `cpu` | Selects configuration and dataflow |
| Key under `artifacts.nodes` | `planar` | CLI looks up a Node lock |
| `artifact_id` | `distance-query-0.1.0-linux-x86_64` | Identifies a specific build for the platform |
| `entrypoint` | `distance_query` | Runtime executable name used in `required_binaries` |
| `dataflow.yaml → nodes[].id` | `geometry` | Identifies an instance in port references such as `geometry/tool_out` |
| `endpoint_id` and `operation` | `geometry.planar` and `distance` | Identify the service and operation that handle a request |
| `implementation_id` | `geometry.euclidean` | Identifies the Tool implementation |
| `tool_id` | `geometry.distance` | Used by the Agent, Tool allowlist and context lookup |

Trace each field through the [manifest](../../../example/planar-distance/skill/skill.yaml), [dataflow](../../../example/planar-distance/skill/profiles/cpu/dataflow.yaml) and [Gateway configuration](../../../example/planar-distance/skill/profiles/cpu/gateway.yaml). Maintain the display name, distribution repository and executable name separately. Keep artifact locks and port references stable when changing display text.

## Decide what to extend

| Change | Deliverable | Regression check |
| --- | --- | --- |
| Task steps or success criteria | `SKILL.md` and related examples | Agent selects the right Tool and verifies the goal |
| Parameters, camera aliases or checkpoint paths | Profile configuration | Context, units and output shape |
| Multiple hardware setups or topologies | Additional profile | Install, start and stop each profile separately |
| New driver, protocol conversion, solver or inference backend | Independent Node | Port contract, dependencies and failure handling |
| New public operation | New or extended ToolSpec and Endpoint | Semantics, permitted calls and results |
| Distinct task and workflow | Separate Skill | End-to-end execution and versioned delivery |

Fill in the [Node contract](templates/node-contract.md), then continue to [Node interfaces](02-node.md) or [Skill layout](07-skill.md).
