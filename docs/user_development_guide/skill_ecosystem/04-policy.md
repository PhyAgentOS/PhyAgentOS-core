# 04 · Policies and benchmarks

[English](04-policy.md) | [简体中文](04-policy_zh.md) · [Skill ecosystem guide](README.md)

An independent policy Node converts observations and instructions into actions. A benchmark Node manages the environment, episode budget and scoring. They exchange state, images, commands and actions through an agreed interface. This lets the same policy work with a replay source, simulator or robot adapter.

## Select a model entry point

| Implementation | Required inputs | First check |
| --- | --- | --- |
| [LeRobot runner](https://github.com/PhyAgentOS/operator-lerobot-runner) | Supported LeRobot checkpoint, feature names, camera aliases and action channels | Run single-frame inference to check transforms and actions |
| [OpenPI runner](https://github.com/sxshco/operator-openpi-runner) | Native training config, checkpoint, normalization statistics, tokenizer and matching OpenPI environment | Use `infer-once` to check the full chunk, then test execution of its prefix online |
| [VLM action policy](https://github.com/PhyAgentOS/operator-vlm-action-policy) | Instruction, two images, proprioception, model interface and action parser | Validate an H×D chunk and wait for an environment acknowledgment after each step |
| [ReKep policy](https://github.com/liuy2839/ReKep-policy-node) | Observations, keypoints, constraint plan, solver and robot action mapping | Generate interpretable goals from a fixed scene and check the representation the executor expects |

Check the checkpoint format and preprocessing before matching ports. A model family can have several export formats. For example, native OpenPI π0.5 relies on the training configuration for input and output transforms. When switching runners, compare feature order, normalization, inverse transforms and action semantics on the same observation.

With the standard policy plugin, `is_observation_needed()` indicates whether to provide a new observation and `generate_action(observation, alias_for_cameras)` produces actions. A custom runner can own its event loop and expose a Tool Endpoint as needed.

## Specify observations and actions

| Subject | Contract | Test |
| --- | --- | --- |
| State | Names, order, units and frame for `proprio_state` | Swap same-shaped fields and verify name-based mapping or explicit rejection |
| Images | Map ports such as `image/main` to model keys, RGB order and dimensions | Feed a distinct marker image to each input |
| Instructions | Encoding, task text, switch and reset timing | Change instructions in one scene and check that old actions clear |
| Actions | `JointCommand` channel names, dimensions, absolute or delta values, scales and gripper meaning | Inspect every decoded quantity for a fixed observation |
| Time | Episode ID, frame number, action rate, chunk length H and executed steps M | Inject late, duplicate and pre-reset frames and check isolation |
| Failure | Missing view, invalid value, timeout or solver failure | Check for a visible error and removal of stale commands |

Benchmarks also use `JointCommand` to transport named action vectors. [LIBERO](https://github.com/PhyAgentOS/benchmark-libero/tree/stable/1.x) consumes seven values. [HumanoidDojo](https://github.com/PhyAgentOS/other-benchmark-humanoiddojo) takes 78 values, comprising 64 motion features and 14 hand targets. The environment decoder determines the physical effect of each channel.

## Manage episodes

This sequence follows the OpenPI runner in session mode. `PolicyCommand` and `PolicyCommandStatus` travel inside the graph. The Gateway manages the caller-facing Session.

1. Start `policy.runner/serve` and wait for `running`.
2. Send `start` and `set_instruction`. Create a unique `request_id` for this episode, send `reset_scene` and wait for the matching `done`.
3. Send state and images one frame at a time. In `strict` mode, match all inputs by `episode=request_id` and zero-based `frame_id`. In `ordered` mode the producer ensures lockstep ordering and episode isolation.
4. Advance the environment after receiving the corresponding action. The policy caches a chunk and runs inference again after executing the configured prefix. Record environment steps and model decisions separately.
5. Reset caches and the random seed between episodes. At the end of the batch, send the internal stop command and close the Tool Session.

## Integrate an external solver

For a ReKep-style policy, first identify whether its output represents a target pose, delta, trajectory or joint command. A downstream adapter can convert pose goals into `MovePose` requests. Supply the motion service with the URDF, tool frame and current joints. For joint commands, the execution layer checks joint constraints.

External IK solves downstream goals. A policy that also scores candidate poses with IK needs a solver connected through its robot configuration or solver interface. Validate candidate scoring and final trajectory generation separately. This design requires those interfaces in the selected implementation. Check the ports of the exact Node version before wiring it.

## Develop a benchmark

Keep the task catalog, initial states, seeds, native step budgets and scorer in the benchmark. Expose a read-only `describe` operation to list tasks and versions. Have `run` accept the task selection and manage simulation, progress, stop and result delivery according to the ToolSpec. Preserve task ID, termination reason, steps, metrics, result file and optional video reference per episode.

### PAMM with π0.5

See the [PAMM benchmark](https://github.com/sxshco/benchmark-pamm), [OpenPI runner](https://github.com/sxshco/operator-openpi-runner) and [Franka model](https://huggingface.co/pamm-project/pamm-franka-simulation-pi0.5). In `pamm` 0.2.0, `pi05` selects MIX. The profiles `pi05_f`, `pi05_c`, `pi05_g` and `pi05_s` select F, C, G and S respectively.

| Stage | Agent request | Evidence and next step |
| --- | --- | --- |
| Load | `pamm.policy` with `{}` | Record the policy Session ID and wait for running |
| Select | `pamm.benchmark.describe` with `{"suite":"agent40"}` | Check indices, initial states, catalog digest and budgets |
| Execute | `pamm.benchmark.run` with `{"suite":"agent40","task_ids":[0]}` | Track the benchmark Session ID and progress separately |
| Verify | Read the terminal benchmark result and `result_file` | Check the scored episode count and SR, ISR, CSR, PS and PC |
| Close | Stop the policy Session | Verify resource release and archive versions and results |

A successful `run` indicates that evaluation completed. Task success rates come from the result file. Report diagnostic runs with a shortened `max_steps` separately. Record the native budgets and sample count for a scored run.

Continue with [Node dependencies](05-build.md) and [dataflow wiring](08-composition.md).
