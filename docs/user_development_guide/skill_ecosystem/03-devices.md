# 03 · Devices, perception and motion

[English](03-devices.md) | [简体中文](03-devices_zh.md) · [Skill ecosystem guide](README.md)

Define the physical meaning of every measurement and command before selecting an SDK. The interfaces below follow the [Forge 1.x Node protocols](../track_b/PROTOCOLS.md). The mobile robotics examples use the Forge 2.x repositories identified below.

## Cameras and image viewers

Start with a USB camera feeding an image viewer. The camera enumerates devices, chooses a pixel format, captures frames and encodes them. The viewer decodes and displays frames. Configure the serial number, resolution, frame rate, image port and optical frame. Use a known color chart to check channels, orientation and frame rate.

| Output | Producer contract | Consumer check |
| --- | --- | --- |
| `Image` | `height`, `width`, `encoding`, `step` and `data`. The stride `step` is in bytes per row | Verify `len(data) == step * height` and account for row padding |
| `CompressedImage` | `format` and encoded bytes | Decode using the declared format, such as JPEG or PNG |
| Depth | Document scale, invalid values and alignment to color | Compare depth in metres against a target at a known distance |
| Multiple cameras | Record capture time, extrinsics and aliases | Check time skew, occlusion and coordinate system handedness |

The reference [RealSense](https://github.com/PhyAgentOS/adapter-camera-realsense) and [Orbbec](https://github.com/PhyAgentOS/adapter-camera-orbbec) implementations publish depth as `32FC1` in metres with zero marking invalid samples. For other devices use the scale and invalid-value convention declared by their producers.

## Arms and mobile bases

The [Forge Robot runner](https://github.com/PhyAgentOS/forge/tree/e59693910bb5f9572cf39c5a59475c0747ba76e8/packages/robot) expects `connect()`, `get_state()`, `set_command(command)` and `disconnect()`. A mobile driver can also implement `set_locomotion_command(command)`.

1. When connecting, verify device identity, joint order, supported control modes and enable state.
2. On `tick`, read `JointState`. Use unique entries in `name`. Each of `position`, `velocity` and `effort` is either empty or the same length as `name`.
3. Update the joints in `JointCommand.name` and retain prior targets for the others. Rotary joints use rad, rad/s and Nm. Linear joints use m, m/s and N. Define arbitration for multiple writers.
4. In the body frame `vx` points forward, `vy` left and `wz` counterclockwise. Use m/s and rad/s. Specify speed limits, watchdog behavior and lateral motion support.
5. End control and release the connection according to the device procedure. Test recovery from stale commands, disconnection, emergency stop and re-enabling.

A [Piper](https://github.com/PhyAgentOS/adapter-robot-piper) leader publishes `state`. A follower accepts `master_state` or `action`. A dual-arm router can prefix joint names, aggregate states and route sparse commands by joint ownership. Test the mapping with a single left-arm joint and inspect the set of commanded joints.

## Lidar, localization and navigation

The mobile examples use Forge 2.x and Dora 1.x. See the [version index](11-sources.md) for source locations.

[Livox MID-360](https://github.com/PhyAgentOS/adapter-lidar-livox-mid360) bridges ROS 2 driver data into `point_cloud` and `imu`. Odometry consumes both streams and estimates pose. Use metres for point coordinates, rad/s for angular velocity and m/s² for acceleration. Record extrinsics, clock sources and handling of missing samples.

| Node | Inputs or backend | What to inspect |
| --- | --- | --- |
| Odometry | Point cloud, IMU and frame transforms | Direction and continuity of `odometry_pose` and `base_pose` |
| Mapping | Dora commands and ROS 2 scans, transforms and map services | Mapping status, save response and map file |
| Localization | Map, localization backend and startup commands | `pose` and `health` |
| Navigation | Goal, control authorization, `localization_health` and `base_feedback` | `status` and `locomotion_command` |

Use the port tables in each repository to identify the Dora and ROS 2 boundaries. Replay recorded data to validate pose and health first, then test stopping on loss of localization in simulation.

## Pose goals, inverse kinematics and controllers

A tool-center-point goal flows through several components.

```text
MovePose ─▶ motion_server loads the robot model and solves IK
         ─▶ FollowJointTrajectory ─▶ trajectory controller ─▶ JointCommand
Gripper  ─▶ GripperCommand        ─▶ gripper controller    ─▶ JointCommand
```

- A pose goal includes `reference_frame`, `target_frame`, position and `qx/qy/qz/qw`. The motion service checks reachability using the model, current joints, limits and tolerances. Use `MoveJoints` for known joint targets.
- Trajectory points carry nanoseconds relative to the start. The controller executes against that timeline and feedback. Document the gripper coordinate as an opening or angle and specify its positive direction.
- For custom hardware, supply the solver with the URDF, referenced assets, joint group, base and tool frames. Validate names and forward kinematics before applying IK to a known reachable pose and checking the result with forward kinematics. A policy that uses IK for reachability scoring also needs the matching model and calibration.

## From simulation to hardware

The [MuJoCo Node](https://github.com/PhyAgentOS/operator-simulator-mujoco/tree/0a84a1a81807b467338e696032a38b084cb35747) accepts commands on `action` or `action/<source>` and publishes `proprio_state`, `image/*` and optional `depth/*`. Configure physics substeps, control period, actuator mapping and logical gripper state separately. Scene resets use the simulator-specific `sim_command` input.

Create a separate hardware profile. Verify read-only state and frame alignment first. Run bounded motion checks under site authorization with limits and emergency stop available. Record device model, calibration version, safeguards and feedback. Report simulation and hardware results separately.

Next, see [policies and benchmarks](04-policy.md) or [composition](08-composition.md).
