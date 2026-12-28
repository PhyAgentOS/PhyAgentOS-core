# 11 · Source and version index

[English](11-sources.md) | [简体中文](11-sources_zh.md) · [Skill ecosystem guide](README.md)

Select a repository by capability, then pin a version. Compatibility depends on Core, the Dora CLI, coordinator, daemon, Node SDKs, Forge message packages and Gateway. Record the source commit for builds and the exact artifact ID and digest for installed Nodes.

## Select a runtime family

| Goal | Version selection | Scope |
| --- | --- | --- |
| Run this guide's example | Core v1.2.0, Dora 0.4.1, forge-msgs 1.3.1, forge-tool 1.0.1 and Gateway v1.1.0 | Use the [direct dependencies](../../../example/planar-distance/requirements.txt) and [Node locks](../../../example/planar-distance/skill/skill.yaml) |
| Maintain a Forge 1.x graph | Check each repository's compatibility table for `stable/1.x`, a compatible commit or the original lock | Keep Dora 0.4.x and all peers aligned |
| Study Forge 2.x | Select code targeting Forge 2.x and Dora 1.x | Migrate the runtime, messages, Gateway and peers together and validate the graph |

The [LIBERO migration notes](https://github.com/PhyAgentOS/benchmark-libero) and [Gateway branch table](https://github.com/PhyAgentOS/adapter-forge-gateway) show how each repository handles version lines. The links below locate implementations. Branch tips change over time.

### Migrate from Forge 1.x to 2.x

The [Gateway migration](https://github.com/PhyAgentOS/adapter-forge-gateway) uses Dora 1.0.1, Forge Common 2.x starting at 2.1.0 and `forge-tool[dora]` 2.x for validation. Prepare an independent environment for the migration.

1. List all entry points, message packages and peer versions. Check support for the target line and preserve the original environment and locks.
2. Align the CLI, coordinator, daemon and language SDKs. Regenerate locks and build all executables.
3. Exercise minimal graphs to verify message decoding, registration, inputs, outputs and shutdown. Connect the tested Nodes to a full graph with the Gateway.
4. Replay identical inputs against both versions and compare outcomes, error paths and shutdown. Build new artifacts and version the Skill after the checks pass.

## Core and Forge

| Question | Start here |
| --- | --- |
| How do I compose and deploy a Skill? | [Integration overview](../README.md) · [Skill development](../track_b/SKILL_DEVELOPMENT.md) |
| Where are existing Nodes? | [Repository catalog](../track_b/REPOSITORIES.md) · [Node protocols](../track_b/PROTOCOLS.md) |
| How does a Tool call reach a process? | [Runtime example](../track_b/RUNTIME.md) · [Tool API and task lifecycle](../../forge/README.md) |
| How does Core validate and launch a Bundle? | [Packager](../../../scripts/package_skill.py) · [Manifest parser](../../../PhyAgentOS/skill_runtime/manifest.py) · [Installer](../../../PhyAgentOS/skill_runtime/installer.py) |
| How are messages encoded? | [Forge 1.x messages](https://github.com/PhyAgentOS/forge/tree/e59693910bb5f9572cf39c5a59475c0747ba76e8/interfaces/forge_msgs) · [Policy plugin interface](https://github.com/PhyAgentOS/forge/blob/e59693910bb5f9572cf39c5a59475c0747ba76e8/packages/policy/src/forge_policy/policy_protocol.py) |

## Find an implementation by Node type

| Type | Source | What to study |
| --- | --- | --- |
| Gateway | [Forge Gateway](https://github.com/PhyAgentOS/adapter-forge-gateway/tree/stable/1.x) | ToolSpecs, provider routing, leases and readiness |
| Imaging | [USB](https://github.com/PhyAgentOS/adapter-camera-usb/tree/stable/1.x) · [RealSense](https://github.com/PhyAgentOS/adapter-camera-realsense/tree/stable/1.x) · [Viewer](https://github.com/PhyAgentOS/adapter-viewer-image/tree/stable/1.x) | Rust builds, Python SDK, pixel and depth representation |
| Robots | [Piper](https://github.com/PhyAgentOS/adapter-robot-piper/tree/stable/1.x) · [SO101](https://github.com/PhyAgentOS/adapter-robot-so101/tree/stable/1.x) | Leader and follower roles, joint order and device buses |
| Motion and control | [Motion](https://github.com/PhyAgentOS/operator-motion/tree/stable/1.x) · [Controls](https://github.com/PhyAgentOS/operator-controls/tree/stable/1.x) · [Gripper Policy](https://github.com/PhyAgentOS/operator-gripper-action-policy/tree/stable/1.x) | Goals, planning, trajectories and independent gripper control |
| Simulation | [MuJoCo](https://github.com/PhyAgentOS/operator-simulator-mujoco/tree/stable/1.x) · [Sim Control](https://github.com/PhyAgentOS/operator-sim-control-policy/tree/stable/1.x) | Scene, action ports and reset |
| Pose policies | [Relative Pose](https://github.com/PhyAgentOS/operator-relative-pose-policy/tree/stable/1.x) · [Effector Action](https://github.com/PhyAgentOS/operator-effector-action-policy) | Relative transforms and execution interfaces. Effector Action illustrates Forge 2.x |
| Multiple devices | [Robot Router](https://github.com/PhyAgentOS/operator-robot-router) | Forge 2.x state aggregation and sparse command routing |
| Lidar and estimation | [MID-360](https://github.com/PhyAgentOS/adapter-lidar-livox-mid360) · [Odometry](https://github.com/PhyAgentOS/operator-odometry) | Forge 2.x ROS 2 bridge and odometry |
| Mobile robots | [Mapping](https://github.com/PhyAgentOS/operator-mapping) · [Localization](https://github.com/PhyAgentOS/operator-localization) · [Navigation](https://github.com/PhyAgentOS/operator-navigation) | Forge 2.x maps, health, base feedback and authorization |
| Model backends | [LeRobot](https://github.com/PhyAgentOS/operator-lerobot-runner) · [OpenPI](https://github.com/sxshco/operator-openpi-runner) | Checkpoints, action chunks and persistent Sessions |
| Visual reasoning | [VLM Policy](https://github.com/PhyAgentOS/operator-vlm-policy) · [VLM Action Policy](https://github.com/PhyAgentOS/operator-vlm-action-policy) | Structured visual inference and closed-loop action generation |
| Constraint solving | [ReKep](https://github.com/liuy2839/ReKep-policy-node) | Constraint plans, robot profiles, solvers and host adaptation |
| Evaluation | [LIBERO](https://github.com/PhyAgentOS/benchmark-libero/tree/stable/1.x) · [HumanoidDojo](https://github.com/PhyAgentOS/other-benchmark-humanoiddojo) · [PAMM](https://github.com/sxshco/benchmark-pamm) | Task catalogs, episode management, observations, actions and results |

## Find a Skill by composition pattern

- **One Tool and one provider.** [Planar distance](../../../example/planar-distance/README.md) demonstrates packaging, registration, readiness and synchronous calls.
- **Multiple control paths.** [robot-control-sim](../track_b/RUNTIME.md) connects simulation, motion planning and controllers.
- **Separate perception and environment Tools.** The [VLM MuJoCo example](https://github.com/PhyAgentOS/operator-vlm-policy/tree/main/examples/mujoco_skill) exposes `vlm.infer` and `sim.observe` through separate Endpoints so you can trace inference and observation independently.
- **One benchmark, several checkpoints.** [PAMM and π0.5](04-policy.md) select models through profiles while retaining the task interface.

Find released artifacts in distribution repositories such as [OpenPI](https://github.com/PhyAgentOS/operator-openpi-runner), [PAMM](https://github.com/PhyAgentOS/other-benchmark-pamm) and [ReKep](https://github.com/PhyAgentOS/operator-rekep-policy). For algorithm and build details, use the corresponding source links above.
