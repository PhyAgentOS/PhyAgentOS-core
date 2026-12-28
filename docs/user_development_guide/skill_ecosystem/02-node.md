# 02 · Node interfaces

[English](02-node.md) | [简体中文](02-node_zh.md) · [Skill ecosystem guide](README.md)

Start with the result that a downstream consumer needs and work back to the inputs. Group behavior that you can test, install and upgrade as a unit. Share the port and message contract and keep device SDKs, model loaders and solvers inside the implementation.

## Choose an implementation

- **Adapter** connects an external system. Examples include device capture, driver communication, display and HTTP Gateways. Document discovery, connection parameters, exclusive resources and cleanup order.
- **Operator** processes inputs inside the dataflow. Localization, control, inference and simulation are common examples. Describe the state cache, triggers, inference rate and output constraints.
- **Other** covers independently distributed components such as benchmarks. Specify task selection, reset behavior, episode budgets, scoring and result files.

These categories help organize repositories and artifacts. Wire each Node according to its actual ports. Check the [Forge interfaces and existing implementations](11-sources.md) first. A driver or policy built on a standard runner needs the plugin interface of that runner. A custom event loop can support multiple synchronized streams, background work or a dedicated handshake.

## Describe ports so peers can test them

Record the direction, port ID, message type, trigger, units or frame, time semantics, freshness and queue policy. This is the complete interface of the [distance provider](../../../example/planar-distance/node/provider.py).

| Direction | Local port | Peer | Payload and timing |
| --- | --- | --- | --- |
| Input | `tick` | `dora/timer/millis/100` | Check registration and renewal deadlines |
| Input | `tool_in` | `gateway/geometry_out` | `ToolMessage` carrying a registration response or invocation |
| Output | `tool_out` | `geometry_in` on `gateway` | `ToolMessage` for registration, results and unregistration |

Dora uses `instance/output` in a `source` reference. The consumer chooses its own input ID. Here the Gateway input `geometry_in` subscribes to `geometry/tool_out`. Several consumers may share one output. A name such as `image/main` is a single port ID.

## Implement the event loop

1. **Start.** Parse configuration, check assets, message versions and units, then connect devices or load the model. Measure startup separately from first-call latency.
2. **Receive.** Dispatch on event type and input ID. Use the Forge SDK to convert between Arrow and domain objects. The example decodes with `ToolMessage.from_arrow` and encodes with `to_arrow()`.
3. **Synchronize.** Keep fresh camera frames and preserve command order and request IDs. For sensor fusion, record capture times, maximum skew and expiry rules. Distinguish transport timestamps from capture timestamps.
4. **Compute.** Check shape, finite values, frames and readiness. Bound the queue for slow inference so that the event loop can process cancellation, shutdown and lease renewal.
5. **Return results.** Associate each output with its input frame, episode or request. Return actionable error codes and recovery conditions.
6. **Stop.** On `STOP`, close admission, finish or cancel outstanding work and release devices and sessions. Tool providers unregister explicitly. Lease expiry covers abrupt exits.

## Test each layer

| Layer | Input | Expected behavior |
| --- | --- | --- |
| Business logic | Known values, limits and invalid types | Correct numbers, units and error categories |
| Message conversion | Fixed input record | Round trip preserves fields, order and precision |
| Event loop | Minimal graph | First frame arrives, stale data follows policy, shutdown and restart work |
| Tool provider | Registration, valid request and invalid request | Correct routing, traceable response and continued availability |
| Release artifact | Archive and declared host dependencies | Works outside the source directory and resolves assets |

Continue with [devices and motion](03-devices.md) or [policies and evaluation](04-policy.md), then [build the Node archive](05-build.md).
