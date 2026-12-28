# 03 · 设备、感知与运动

[English](03-devices.md) | [简体中文](03-devices_zh.md) · [Skill 生态开发指南](README_zh.md)

设备接入先确定测量值或命令的物理含义，再确定 SDK 和运行时。以下接口以 [Forge 1.x 节点协议](../track_b/PROTOCOLS_zh.md)为基线。

## 相机与图像查看器

以 USB 相机到图像查看器为第一条链路。相机负责枚举设备、选择像素格式、采样并编码。查看器负责解码和显示。把设备序列号、分辨率、帧率、图像端口和光学坐标系写入配置，用一张已知色块图核对颜色、方向和帧率。

| 输出 | 写入规则 | 接收端验证 |
| --- | --- | --- |
| `Image` | `height`、`width`、`encoding`、`step`、`data`，`step` 为每行字节数 | `len(data) == step * height`，逐行处理填充字节 |
| `CompressedImage` | `format` 和编码后的字节流 | 按 JPEG、PNG 等声明格式解码 |
| 深度图 | 记录尺度、无效值、与彩色图的对齐方式 | 用已知距离靶标核对米制深度 |
| 多路图像 | 记录采样时间、外参和相机别名 | 检查时间差、遮挡和左右手坐标变换 |

[RealSense](https://github.com/PhyAgentOS/adapter-camera-realsense) 与 [Orbbec](https://github.com/PhyAgentOS/adapter-camera-orbbec) 的参考实现以 `32FC1` 输出米制深度，零表示无效。接入另一型号时，以生产者给出的尺度和无效值规则解释数据。

## 机械臂与移动底盘

采用 [Forge Robot runner](https://github.com/PhyAgentOS/forge/tree/e59693910bb5f9572cf39c5a59475c0747ba76e8/packages/robot) 时，实现 `connect()`、`get_state()`、`set_command(command)`、`disconnect()`。支持底盘的驱动还可实现 `set_locomotion_command(command)`。

1. 连接时校验设备标识、关节顺序、支持的控制模式和使能状态。
2. 在 `tick` 到来时读取 `JointState`。`name` 中每项唯一，`position`、`velocity`、`effort` 分别使用等长列表或空列表。
3. 按 `JointCommand.name` 更新指定关节，其余关节保留原目标。旋转关节使用 rad、rad/s、Nm，直线关节使用 m、m/s、N。针对多个写入源定义仲裁规则。
4. 底盘在机体系中使用 `vx` 向前、`vy` 向左、`wz` 逆时针。线速度为 m/s，角速度为 rad/s。明确速度上限、超时停车和侧移能力。
5. 退出时按设备流程结束控制并释放连接。验证断流、断连、急停和重新使能的恢复条件。

[Piper](https://github.com/PhyAgentOS/adapter-robot-piper) 的主臂通过 `state` 发布状态，从臂可接收 `master_state` 或 `action`。双臂系统可在路由层给关节加唯一前缀，将反馈合并为统一向量，再按关节归属拆分稀疏命令。测试时只指定左臂一个关节，核对下发目标集合。

## 雷达、定位与导航

本节的移动机器人案例采用 Forge 2.x 和 Dora 1.x，展示各节点之间的职责分工。对应仓库见[版本索引](11-sources_zh.md)。

[Livox MID-360](https://github.com/PhyAgentOS/adapter-lidar-livox-mid360) 将 ROS 2 驱动输出桥接到 `point_cloud` 与 `imu`。里程计消费两路数据并输出位姿。点云坐标使用米，IMU 角速度用 rad/s，加速度用 m/s²。为每个传感器记录外参、时间基准和样本缺失处理。

| 节点 | 开发时需要连接的内容 | 可观察结果 |
| --- | --- | --- |
| 里程计 | 点云、IMU、坐标变换 | `odometry_pose`、`base_pose` 的方向和连续性 |
| 建图 | Dora 命令与 ROS 2 后端的扫描、变换、地图服务 | 建图状态、保存请求结果和地图文件 |
| 定位 | 地图、定位后端与启动命令 | `pose` 和 `health` |
| 导航 | 目标、控制授权、`localization_health`、`base_feedback` | `status` 和 `locomotion_command` |

按各仓库的端口表配置 Dora 与 ROS 2 的边界。先用录制数据验证位姿和健康信号，再在仿真中验证定位失效时的停车行为。

## 位姿、逆运动学与控制器

把“将工具中心移动到目标位姿”拆成以下责任。

```text
MovePose 目标 ─▶ motion_server 读取机器人模型并求解 IK
              ─▶ FollowJointTrajectory ─▶ 轨迹控制器 ─▶ JointCommand
夹爪目标      ─▶ GripperCommand        ─▶ 夹爪控制器 ─▶ JointCommand
```

- 位姿目标指明 `reference_frame`、`target_frame`、位置和 `qx/qy/qz/qw`。运动服务依据机器人模型、当前关节、限位和容差判断可达性。已有目标关节角时可使用 `MoveJoints`。
- 轨迹点的时间是相对起点的纳秒值。控制器依据时序和反馈执行。具体夹爪坐标由控制器定义，记录开度或角度及正方向。
- 自定义机器人将 URDF、关联资源、关节组、基座和工具帧交给实际读取模型的求解器。先验证关节名映射和正运动学，再用已知可达目标进行 IK 回代。策略内部可达性评分也使用 IK 时，需要让该评分调用同一机器人模型及标定。

## 仿真到真机

[MuJoCo 节点](https://github.com/PhyAgentOS/operator-simulator-mujoco/tree/0a84a1a81807b467338e696032a38b084cb35747) 通过 `action` 或 `action/<source>` 接收命令，通过 `proprio_state`、`image/*` 和可选的 `depth/*` 输出观测。分别标定物理子步、控制周期、关节到执行器的映射和逻辑夹爪状态。场景重置由仿真专用的 `sim_command` 接口提供。

切换真机时单独建立 Profile。先只读状态并对齐坐标系，再在具备现场授权、急停与限位保护的环境中做受限动作验收。记录设备型号、标定版本、现场保护条件和实际反馈。仿真结果与实机结果分栏提交。

继续阅读[策略与评测](04-policy_zh.md)或[组合与替换](08-composition_zh.md)。
