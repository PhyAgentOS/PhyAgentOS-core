# 01 · 运行架构

[English](01-architecture.md) | [简体中文](01-architecture_zh.md) · [Skill 生态开发指南](README_zh.md)

一个 Skill 描述 Agent 可以完成的任务、任务所需的工具，以及提供这些工具的数据流。一个 Node 是可独立构建和安装的运行单元。相同的 Node 可以在多个 Skill 或多个 Profile 中复用。

## 从一次调用理解系统

开发者在 Skill 中声明 `geometry.distance`。Agent 读取任务说明，Core 选择 `cpu` 配置并启动 Dora 数据流。计算节点向 Gateway 注册 `geometry.planar` 端点。Gateway 将外部工具名映射到该端点的 `distance` 操作。调用方传入两个以米为单位的偏移量，按输出 schema 读取距离。

| 层次 | 维护对象 | 输出 |
| --- | --- | --- |
| 应用 | Agent、任务目标、成功判据 | 任务计划、执行记录、核验结论 |
| Skill | `SKILL.md`、`skill.yaml`、Profile | 使用说明、依赖、可用工具集合 |
| 调用 | Gateway、ToolSpec、Endpoint | 参数校验、路由、结果、调用状态 |
| 数据流 | Dora 实例、端口、定时器和队列 | 进程拓扑及消息传递 |
| 节点 | 设备适配、算法、推理或评测逻辑 | 可执行入口和运行资源 |
| 分发 | Node 归档、Skill 归档、Registry | 按版本和摘要解析的安装内容 |

**高频数据**沿 Dora 端口流动，例如相机图像、关节状态和控制命令。**任务调用**经 Gateway 到提供能力的节点，例如启动策略、查询任务和执行评测。图像采集、数据变换等内部节点可以只提供数据端口。Agent 通过工具操作整条链路。

## 同一个例子里的九个名字

| 所在位置 | 示例值 | 用途 |
| --- | --- | --- |
| `skill.yaml → name` | `planar-distance` | Core 选择安装和运行的 Skill |
| `profiles` 的键 | `cpu` | 选择一组配置和数据流 |
| `artifacts.nodes` 的键 | `planar` | CLI 查找节点锁的标识 |
| `artifact_id` | `distance-query-0.1.0-linux-x86_64` | 指定交付的版本及平台制品 |
| `entrypoint` | `distance_query` | 运行目录中的程序名，也是 `required_binaries` 使用的值 |
| `dataflow.yaml → nodes[].id` | `geometry` | 当前图中引用端口的进程实例，例如 `geometry/tool_out` |
| `endpoint_id` 和 `operation` | `geometry.planar`、`distance` | 消息到达的服务端点及其操作 |
| `implementation_id` | `geometry.euclidean` | 标识工具实现 |
| `tool_id` | `geometry.distance` | Agent、工具白名单和上下文查询使用的名称 |

对照 [manifest](../../../example/planar-distance/skill/skill.yaml)、[数据流](../../../example/planar-distance/skill/profiles/cpu/dataflow.yaml) 和 [Gateway 配置](../../../example/planar-distance/skill/profiles/cpu/gateway.yaml) 可逐项追踪。平台展示名、发布仓库名和命令行入口分别维护。修改展示名时保持已有制品锁和端口引用稳定。

## 确定开发边界

| 变化发生在哪里 | 选择的交付单元 | 需要回归的行为 |
| --- | --- | --- |
| 任务步骤、成功判据 | `SKILL.md` 和关联示例 | Agent 能选对工具并核验任务 |
| 参数、相机别名、检查点路径 | Profile 配置 | 工具上下文、单位和输出形状 |
| 多套硬件或运行拓扑长期共存 | 增加 Profile | 每一分支单独安装启动和停止 |
| 新驱动、协议转换、求解器、模型后端 | 独立 Node | 端口契约、依赖和异常退出 |
| 新的用户能力 | 新建或扩展 ToolSpec 与 Endpoint | 调用语义、权限范围和结果 |
| 新的任务目标和使用流程 | 独立 Skill | 端到端任务与版本交付 |

按这个边界写一份[节点接口表](templates/node-contract_zh.md)，再进入[节点实现](02-node_zh.md)或[Skill 组织](07-skill_zh.md)。
