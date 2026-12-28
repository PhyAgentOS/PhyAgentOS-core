# 04 · 策略与评测

[English](04-policy.md) | [简体中文](04-policy_zh.md) · [Skill 生态开发指南](README_zh.md)

独立策略节点负责把观测和指令变成动作。评测节点管理场景、任务预算和计分。双方通过约定好的状态、图像、命令和动作交互。这样的边界允许同一策略连接回放器、仿真环境或机器人适配层。

## 为模型选入口

| 模型与实现 | 需要准备的内容 | 第一项验证 |
| --- | --- | --- |
| [LeRobot runner](https://github.com/PhyAgentOS/operator-lerobot-runner) | runner 支持的 LeRobot 检查点、特征名、相机别名及动作通道 | 用单帧命令验证输入转换和动作输出 |
| [OpenPI runner](https://github.com/sxshco/operator-openpi-runner) | 原生训练配置、检查点、归一化统计、tokenizer 和配套 OpenPI 环境 | 用 `infer-once` 验证完整动作块，再测在线前缀执行 |
| [VLM 动作策略](https://github.com/PhyAgentOS/operator-vlm-action-policy) | 指令、双路图像、本体状态、模型接口与动作解析器 | 校验 H×D 动作块，每步收到环境确认后继续 |
| [ReKep 策略](https://github.com/liuy2839/ReKep-policy-node) | 观测、关键点与约束计划、求解器、机器人动作映射 | 从固定场景生成一组可解释目标，并核验执行端需要的动作表示 |

选型时先读检查点格式和预处理，再核对端口。一个模型系列可以有多种导出格式。例如原生 OpenPI π0.5 依赖训练配置中的输入输出变换。迁移到另一 runner 时，用同一观测比较特征顺序、归一化、反归一化和动作语义。

使用标准策略插件时，`is_observation_needed()` 表示是否需要新观测，`generate_action(observation, alias_for_cameras)` 生成动作。自有 runner 可以直接管理事件循环，并按需提供工具端点。

## 写清观测与动作契约

| 项目 | 双方约定 | 检验方法 |
| --- | --- | --- |
| 状态 | `proprio_state` 的名字、顺序、单位和参考系 | 交换同维字段，验证按名称映射或明确报错 |
| 图像 | `image/main` 等端口到模型键的映射、RGB 顺序、尺寸 | 为每路输入分配独立的标记图 |
| 指令 | 编码、任务文本、切换和重置时机 | 同一场景更换指令后清空旧动作 |
| 动作 | `JointCommand` 各通道名、维数、绝对量或增量、尺度和夹爪含义 | 固定观测，逐项检查解码出的物理量 |
| 时间 | 回合 ID、帧号、动作频率、动作块长度 H 与执行步数 M | 发送迟到帧、重复帧、重置前的响应并检查隔离 |
| 失败 | 缺图、非法数值、超时或求解失败时的返回和停机方式 | 确认错误可见，过期动作得到清除 |

`JointCommand` 在评测中也能承载命名动作向量。以 [LIBERO](https://github.com/PhyAgentOS/benchmark-libero/tree/stable/1.x) 的 7 维动作和 [HumanoidDojo](https://github.com/PhyAgentOS/other-benchmark-humanoiddojo) 的 78 维动作为例，后者包含 64 维运动表示与 14 维手部目标。两端的解码器决定每个数值如何作用于环境。

## 回合管理

以下顺序对应 OpenPI runner 的会话模式。`PolicyCommand` 和 `PolicyCommandStatus` 在数据流内传递，Gateway 负责面向调用方的会话。

1. 启动 `policy.runner/serve`，等待会话进入 `running`。
2. 上游发送 `start`、`set_instruction`，随后为本回合创建唯一的 `request_id` 并发送 `reset_scene`。等待对应的 `done`。
3. 按帧提交状态与图像。`strict` 模式用 `episode=request_id`、从 0 开始的 `frame_id` 对齐各路输入。`ordered` 模式由上游保证锁步顺序和回合隔离。
4. 收到对应帧动作后推进环境。动作块由策略缓存，执行配置的前缀步数后重新推理。记录实际环境步数和模型决策次数。
5. 进入下一回合前重置缓存和随机种子。整批结束时发送内部停止命令，回收工具会话。

## 接入独立求解器

以 ReKep 类策略为例，先明确输出为末端目标、增量、轨迹或关节命令。输出末端目标时，可由下游适配节点将其转换成 `MovePose`，把 URDF、工具帧和当前关节交给运动服务。输出关节命令时，执行层按关节约束检查目标。

外置 IK 负责下游目标求解。策略在搜索过程中还要用 IK 对候选位姿评分时，需在策略的机器人配置或求解接口中接入对应实现。两处分别验证，记录候选筛选结果和最终轨迹。这个组合方案需要开发者实现相应接口，具体节点已有的端口以其发布版本为准。

## 开发 Benchmark

评测端保存任务目录、初态、种子、原生步数预算和计分器。用一个只读 `describe` 操作列出可选任务及版本。用 `run` 接收任务选择并管理仿真循环，按其 ToolSpec 提供进度、停止和最终结果。每个回合保留任务 ID、终止原因、步数、指标、结果文件和可选的视频引用。

### PAMM 与 π0.5 的组合实例

参考 [PAMM 评测源码](https://github.com/sxshco/benchmark-pamm)、[OpenPI 推理源码](https://github.com/sxshco/operator-openpi-runner) 和 [Franka 模型](https://huggingface.co/pamm-project/pamm-franka-simulation-pi0.5)。在 `pamm` 0.2.0 的配置中，`pi05` 选择 MIX，`pi05_f`、`pi05_c`、`pi05_g`、`pi05_s` 分别选择 F、C、G、S。

| 阶段 | Agent 调用 | 结果与下一步 |
| --- | --- | --- |
| 载入 | `pamm.policy`，参数 `{}` | 记录策略 Session ID 并等候 running |
| 选择 | `pamm.benchmark.describe`，例如 `{"suite":"agent40"}` | 核对任务索引、初态、目录摘要和预算 |
| 执行 | `pamm.benchmark.run`，例如 `{"suite":"agent40","task_ids":[0]}` | 单独记录评测 Session ID 和进度 |
| 取证 | 读取评测终态及 `result_file` | 核对计分回合数与 SR、ISR、CSR、PS、PC |
| 退出 | 停止策略 Session | 确认资源释放，归档版本和结果 |

`run` 成功表示这批评测执行完成。任务成功率来自结果文件。缩短 `max_steps` 的诊断运行单独统计，正式评测记录原生预算和样本数。

接下来核对[节点依赖](05-build_zh.md)与[数据流接线](08-composition_zh.md)。
