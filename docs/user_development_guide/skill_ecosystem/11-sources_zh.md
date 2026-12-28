# 11 · 源码索引与版本选择

[English](11-sources.md) | [简体中文](11-sources_zh.md) · [Skill 生态开发指南](README_zh.md)

按要实现的能力选择仓库，再固定版本。Core、Dora CLI、协调器、daemon、节点 SDK、Forge 消息包和 Gateway 共同决定一张数据流的兼容性。复用源码时记录实际提交，安装 Node 时记录精确制品 ID 和归档摘要。

## 先选运行时系列

| 目标 | 版本选择 | 使用范围 |
| --- | --- | --- |
| 本指南的动手实验 | Core v1.2.0、Dora 0.4.1、forge-msgs 1.3.1、forge-tool 1.0.1、Gateway v1.1.0 | 以[直接依赖清单](../../../example/planar-distance/requirements.txt)和[完整节点锁](../../../example/planar-distance/skill/skill.yaml)为准 |
| 维护 Forge 1.x 应用 | 阅读仓库的运行时兼容表，选择 `stable/1.x`、明确兼容的提交或原有锁 | 保持 Dora 0.4.x 和全图依赖一致 |
| 学习 Forge 2.x 实现 | 选择明确标注 Forge 2.x、Dora 1.x 的代码 | 将运行时、消息库、网关和上下游一起迁移并做全图验收 |

[LIBERO 的迁移说明](https://github.com/PhyAgentOS/benchmark-libero)和 [Gateway 分支表](https://github.com/PhyAgentOS/adapter-forge-gateway)展示了各自的版本线。下列链接用于定位实现，分支内容会随维护更新。

### 从 Forge 1.x 迁移到 2.x

以 [Gateway 迁移记录](https://github.com/PhyAgentOS/adapter-forge-gateway)为例，其验证基线使用 Dora 1.0.1、Forge Common 2.1.0 及以上的 2.x 版本和 `forge-tool[dora]` 2.x。实施迁移时按下面的顺序建立一套独立环境。

1. 列出全图入口、消息包和对端版本，确认每个依赖都提供目标版本线的实现。保留原有环境和对应的锁文件。
2. 在新环境中同步 CLI、协调器、daemon 与各语言 SDK，更新锁文件并重新构建所有入口。
3. 为每个节点运行最小数据流，核对消息解码、端点注册、输入输出和退出。把通过单节点测试的实现接入包含 Gateway 的完整数据流。
4. 对照原版本回放相同输入，比较任务结果、异常分支和停止行为。通过后生成新的 Node 制品并更新 Skill 版本。

## Core 与 Forge

| 问题 | 首选资料 |
| --- | --- |
| 如何编排和部署 Skill | [开发总览](../README_zh.md) · [Skill 开发步骤](../track_b/SKILL_DEVELOPMENT_zh.md) |
| 现有节点在哪里 | [仓库及能力映射](../track_b/REPOSITORIES_zh.md) · [节点协议](../track_b/PROTOCOLS_zh.md) |
| 工具调用如何落到进程 | [运行时实例](../track_b/RUNTIME_zh.md) · [Tool API 与任务生命周期](../../forge/README_zh.md) |
| Core 如何检查归档和启动 | [打包器](../../../scripts/package_skill.py) · [manifest 解析](../../../PhyAgentOS/skill_runtime/manifest.py) · [安装器](../../../PhyAgentOS/skill_runtime/installer.py) |
| 消息如何编码 | [Forge 1.x 消息定义](https://github.com/PhyAgentOS/forge/tree/e59693910bb5f9572cf39c5a59475c0747ba76e8/interfaces/forge_msgs) · [策略插件接口](https://github.com/PhyAgentOS/forge/blob/e59693910bb5f9572cf39c5a59475c0747ba76e8/packages/policy/src/forge_policy/policy_protocol.py) |

## 按节点类型找实现

| 类别 | 源码 | 重点阅读 |
| --- | --- | --- |
| Gateway | [Forge Gateway](https://github.com/PhyAgentOS/adapter-forge-gateway/tree/stable/1.x) | ToolSpec、Provider 路由、注册租约、就绪检查 |
| 图像 | [USB](https://github.com/PhyAgentOS/adapter-camera-usb/tree/stable/1.x) · [RealSense](https://github.com/PhyAgentOS/adapter-camera-realsense/tree/stable/1.x) · [Viewer](https://github.com/PhyAgentOS/adapter-viewer-image/tree/stable/1.x) | Rust 构建、Python SDK、像素与深度表达 |
| 机器人 | [Piper](https://github.com/PhyAgentOS/adapter-robot-piper/tree/stable/1.x) · [SO101](https://github.com/PhyAgentOS/adapter-robot-so101/tree/stable/1.x) | 主从模式、关节顺序、串口或总线配置 |
| 运动与控制 | [Motion](https://github.com/PhyAgentOS/operator-motion/tree/stable/1.x) · [Controls](https://github.com/PhyAgentOS/operator-controls/tree/stable/1.x) · [Gripper Policy](https://github.com/PhyAgentOS/operator-gripper-action-policy/tree/stable/1.x) | 目标、规划、轨迹控制、夹爪单独执行 |
| 仿真 | [MuJoCo](https://github.com/PhyAgentOS/operator-simulator-mujoco/tree/stable/1.x) · [Sim Control](https://github.com/PhyAgentOS/operator-sim-control-policy/tree/stable/1.x) | 场景、动作端口与重置操作 |
| 姿态策略 | [Relative Pose](https://github.com/PhyAgentOS/operator-relative-pose-policy/tree/stable/1.x) · [Effector Action](https://github.com/PhyAgentOS/operator-effector-action-policy) | 相对位姿变换与执行端接口，后者参考 Forge 2.x |
| 多设备路由 | [Robot Router](https://github.com/PhyAgentOS/operator-robot-router) | Forge 2.x 的状态聚合、稀疏动作分发 |
| 雷达与估计 | [MID-360](https://github.com/PhyAgentOS/adapter-lidar-livox-mid360) · [Odometry](https://github.com/PhyAgentOS/operator-odometry) | Forge 2.x 的 ROS 2 桥接与里程计 |
| 移动机器人 | [Mapping](https://github.com/PhyAgentOS/operator-mapping) · [Localization](https://github.com/PhyAgentOS/operator-localization) · [Navigation](https://github.com/PhyAgentOS/operator-navigation) | Forge 2.x 的地图、健康状态、底盘反馈与控制授权 |
| 模型后端 | [LeRobot](https://github.com/PhyAgentOS/operator-lerobot-runner) · [OpenPI](https://github.com/sxshco/operator-openpi-runner) | 检查点加载、动作块和常驻会话 |
| 视觉推理 | [VLM Policy](https://github.com/PhyAgentOS/operator-vlm-policy) · [VLM Action Policy](https://github.com/PhyAgentOS/operator-vlm-action-policy) | 结构化视觉结果与闭环动作生成的接口差异 |
| 约束求解 | [ReKep](https://github.com/liuy2839/ReKep-policy-node) | 约束计划、机器人配置、求解器和宿主适配 |
| 评测 | [LIBERO](https://github.com/PhyAgentOS/benchmark-libero/tree/stable/1.x) · [HumanoidDojo](https://github.com/PhyAgentOS/other-benchmark-humanoiddojo) · [PAMM](https://github.com/sxshco/benchmark-pamm) | 任务目录、回合管理、观测动作与评测结果 |

## 按 Skill 组织方式找实例

- **一个工具配一个计算节点**。[平面距离](../../../example/planar-distance/README_zh.md)适合验证构建、注册、就绪和同步调用。
- **一个应用组合多条控制链**。[robot-control-sim](../track_b/RUNTIME_zh.md)展示模拟器、运动规划与控制器怎样协作。
- **感知和环境分开提供工具**。[VLM MuJoCo 示例](https://github.com/PhyAgentOS/operator-vlm-policy/tree/main/examples/mujoco_skill)通过独立端点暴露 `vlm.infer` 和 `sim.observe`，便于分别追踪推理和环境观测。
- **同一评测搭配多个检查点**。[PAMM 与 π0.5](04-policy_zh.md)通过多个 Profile 选择模型，评测端沿用同一组任务接口。

平台制品仓库可用于查找发行文件。例如 [OpenPI 发布仓库](https://github.com/PhyAgentOS/operator-openpi-runner)、[PAMM 发布仓库](https://github.com/PhyAgentOS/other-benchmark-pamm)和 [ReKep 发布仓库](https://github.com/PhyAgentOS/operator-rekep-policy)。阅读算法与构建逻辑时，优先打开上表对应的源码仓库。
