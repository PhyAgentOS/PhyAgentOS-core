# 08 · 组合与替换

[English](08-composition.md) | [简体中文](08-composition_zh.md) · [Skill 生态开发指南](README_zh.md)

从一个具体调用出发，沿工具、端点、进程和数据端口追踪到实际执行者。更换其中一层时，保留调用方依赖的名称和语义。

## 实验一 · 把两个进程连成最小 Skill

以下是[可运行示例](../../../example/planar-distance/skill/profiles/cpu/dataflow.yaml)的完整数据流。`inputs` 左侧表示本节点接收端口，`source` 指向另一个实例的输出或定时器。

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

检查图时，先从 `geometry/tool_out` 找到 Gateway 的 `geometry_in`，再沿 `gateway/geometry_out` 找到 `geometry` 的 `tool_in`。最后确认 Gateway 的 `providers` 正好使用这一对 ID。两条边分别承载注册和调用所需的双向消息。

### 增加第二个 Profile

在示例的构建目录中复制 `skill/profiles/cpu/` 为 `skill/profiles/cpu-slow/`。将副本中计算节点的定时器改为 `dora/timer/millis/250`。在 `skill/skill.yaml` 的 `profiles` 下，与 `cpu` 同级加入以下条目。

```yaml
  cpu-slow:
    dataflow: profiles/cpu-slow/dataflow.yaml
    startup_timeout_s: 60
    required_binaries: [gateway, distance_query]
    required_assets: [profiles/cpu-slow/gateway.yaml]
    required_environment: [DISTANCE_PYTHON]
```

保留原有节点锁和顶层工具列表，将 Skill 版本改为 `0.1.1`，同步更新任务说明。完成[快速上手](../../../example/planar-distance/README_zh.md)的停止步骤后，保留已经验证的节点与终端环境，执行以下命令。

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

两套配置都应通过 `verify.py`。本练习改变的是注册计时检查频率。

## 实例二 · 追踪机器人运动

在 [robot-control-sim 0.1.2 的 mujoco-piper 配置](../track_b/RUNTIME_zh.md)中，一个逻辑端点可以把任务交给多个内部进程。

| 对外工具 | Gateway 对应的端点与操作 | 承接请求的实例 |
| --- | --- | --- |
| `sim.get_robot_info` | `sim.control / get_robot_info` | `sim_control_policy` |
| `sim.move_eef` | `motion.server / move_pose` | `motion_action_policy` |
| `sim.set_gripper_opening` | `gripper.controller / set_opening` | `gripper_action_policy` |

追踪 `sim.move_eef` 时，从 `motion_action_policy` 继续查找运动服务、轨迹控制器、模拟器和反馈路径。换机械臂时，一并检查机器人描述、关节组与顺序、参考系、控制器配置、夹爪坐标、仿真执行器和就绪条件。先用查询工具核对构型，再测试可达与越界目标。

## 实例三 · 在评测中更换策略

下表来自 PAMM 的双视角配置。图中 `policy` 是实例 ID，`openpi_infer` 是该实例的可执行入口。

| 生产端 | 消费端 | 用途 |
| --- | --- | --- |
| `pamm_benchmark/proprio_state` | `policy` 的 `proprio_state` | 本体状态 |
| `pamm_benchmark/image/main`、`pamm_benchmark/image/second` | `policy` 的同名输入 | 主视角与腕部视角 |
| `pamm_benchmark/policy_command` | `policy` 的 `policy_command` | 指令、重置、停止 |
| `policy/policy_command_status` | `pamm_benchmark` 的 `policy_command_status` | 命令回执 |
| `policy/action` | `pamm_benchmark` 的 `action` | 执行一帧动作 |

Gateway 与评测端、策略端各保留一对独立的工具收发端口。PAMM Franka 的策略配置使用 20 维状态、12 维动作和 10 步动作块。替换检查点时，逐项核对训练配置、状态顺序、图像键、统计文件、动作映射和变体。更换 runner 时还需同步节点锁、入口、参数、命令回执与会话协议。

## 根据变更选择文件

| 改动 | 首先编辑 | 联动核对 |
| --- | --- | --- |
| 改频率或队列 | `dataflow.yaml` | 延迟、丢帧、控制周期和续租 |
| 增加相机 | 设备配置、数据流 | 模型输入别名、标定、Gateway 图像就绪条件 |
| 增加操作 | 提供方实现、`gateway.yaml` | 端点描述、`required_tools`、`SKILL.md`、调用示例 |
| 更换节点制品 | `artifacts.nodes` | 入口、`required_binaries`、运行依赖、适用 Profile |
| 修改模型资源 | 模型配置和准备脚本 | 资源版本、摘要、下载路径、首次启动耗时 |
| 修改任务交付 | `SKILL.md` 和任务参数 | 验收输入、业务判据和证据 |

完成组装后执行[验收与排障](09-validation_zh.md)。
