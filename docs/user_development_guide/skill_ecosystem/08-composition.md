# 08 · Composition and substitution

[English](08-composition.md) | [简体中文](08-composition_zh.md) · [Skill ecosystem guide](README.md)

Trace a call from the Tool to the Endpoint, provider process and data ports. When replacing a component, preserve the names and semantics its callers depend on.

## Exercise 1 · Wire a two-process Skill

Here is the complete [example dataflow](../../../example/planar-distance/skill/profiles/cpu/dataflow.yaml). The keys under `inputs` are local port names. Each `source` references a producer's output or a timer.

```yaml
nodes:
  - id: gateway
    path: ${FORGE_RUNTIME_BIN}/gateway
    args: --config gateway.yaml
    inputs:
      tick: dora/timer/millis/50
      geometry_in: {source: geometry/tool_out, queue_size: 32}
    outputs: [tool_response, geometry_out]
  - id: geometry
    path: ${FORGE_RUNTIME_BIN}/distance_query
    inputs:
      tick: dora/timer/millis/100
      tool_in: {source: gateway/geometry_out, queue_size: 32}
    outputs: [tool_out]
```

Trace `geometry/tool_out` to the Gateway's `geometry_in`, then `gateway/geometry_out` to `tool_in` on `geometry`. Check that the Gateway's `providers` use the same pair of IDs. Together the edges carry registration and invocation messages in both directions.

### Add a second profile

In the example directory, copy `skill/profiles/cpu/` to `skill/profiles/cpu-slow/`. In the copy, change the computation Node's timer to `dora/timer/millis/250`. Add this entry alongside `cpu` in the `profiles` mapping in `skill/skill.yaml`.

```yaml
  cpu-slow:
    dataflow: profiles/cpu-slow/dataflow.yaml
    startup_timeout_s: 60
    required_binaries: [gateway, distance_query]
    required_assets: [profiles/cpu-slow/gateway.yaml]
    required_environment: [DISTANCE_PYTHON]
```

Keep the Node locks and top-level Tool list. Set the Skill version to `0.1.1` and update the workflow to describe both profiles. After the [quickstart](../../../example/planar-distance/README.md) shutdown step, reuse the installed Nodes and shell environment.

```bash
python3 build.py --out dist-0.1.1 --gateway inputs/gateway.tar.gz --packager ../../scripts/package_skill.py
paos skill install dist-0.1.1/planar-distance-0.1.1.tar.gz --local --yes
for profile in cpu cpu-slow
do
  paos skill start planar-distance --profile "$profile"
  python3 verify.py
  paos skill stop planar-distance
done
```

Both profiles should pass `verify.py`. The change affects how frequently the provider checks its registration timer.

## Example 2 · Trace a motion command

In the [mujoco-piper profile of robot-control-sim 0.1.2](../track_b/RUNTIME.md), one logical Endpoint can delegate work to multiple processes.

| Public Tool | Gateway Endpoint and operation | Provider instance |
| --- | --- | --- |
| `sim.get_robot_info` | `sim.control / get_robot_info` | `sim_control_policy` |
| `sim.move_eef` | `motion.server / move_pose` | `motion_action_policy` |
| `sim.set_gripper_opening` | `gripper.controller / set_opening` | `gripper_action_policy` |

For `sim.move_eef`, follow `motion_action_policy` through the motion service, trajectory controller, simulator and feedback path. When replacing an arm, check the robot description, joint group and order, frames, controller configuration, gripper coordinate, simulated actuators and readiness conditions. Query the configuration first, then test reachable and out-of-bounds goals.

## Example 3 · Swap a benchmark policy

In PAMM's two-camera graph, `policy` is the process instance and `openpi_infer` is its executable entry point.

| Producer | Consumer | Meaning |
| --- | --- | --- |
| `pamm_benchmark/proprio_state` | `proprio_state` on `policy` | Robot state |
| `pamm_benchmark/image/main` and `pamm_benchmark/image/second` | Same input names on `policy` | Main and wrist views |
| `pamm_benchmark/policy_command` | `policy_command` on `policy` | Instruction, reset and stop |
| `policy/policy_command_status` | `policy_command_status` on `pamm_benchmark` | Command acknowledgment |
| `policy/action` | `action` on `pamm_benchmark` | Action for one frame |

The Gateway has separate Tool port pairs for the benchmark and the policy. The PAMM Franka configuration uses a 20-dimensional state, 12-dimensional action and 10-step chunk. When switching checkpoints, check the training configuration, state order, image keys, statistics, action mapping and variant. A new runner also requires checking the Node lock, entry point, arguments, acknowledgments and Session protocol.

## Find the files affected by a change

| Change | Edit first | Verify together |
| --- | --- | --- |
| Frequency or queue | `dataflow.yaml` | Latency, dropped frames, control rate and lease renewal |
| Additional camera | Device configuration and dataflow | Model aliases, calibration and Gateway image readiness |
| Additional operation | Provider implementation and `gateway.yaml` | Endpoint descriptor, `required_tools`, `SKILL.md` and call examples |
| New Node artifact | `artifacts.nodes` | Entry point, `required_binaries`, runtime dependencies and applicable profiles |
| New model assets | Model configuration and preparation hook | Version, digest, download path and cold-start time |
| Changed workflow | `SKILL.md` and task parameters | Test inputs, business criteria and evidence |

Continue to [validation and troubleshooting](09-validation.md).
