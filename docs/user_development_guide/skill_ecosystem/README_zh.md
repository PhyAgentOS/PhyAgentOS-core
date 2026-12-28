# PhyAgentOS Skill 生态开发指南

[English](README.md) | [简体中文](README_zh.md)

从复用一个 Skill 到发布独立节点。本指南面向机器人应用开发者、设备厂商、算法团队和评测维护者。示例使用 **PhyAgentOS Core v1.2.0、Forge 1.x、Skill manifest v2**。

## 选择起点

| 你的目标 | 阅读顺序 | 完成标志 |
| --- | --- | --- |
| 运行现有 Skill | [安装与验收](09-validation_zh.md) → [理解调用结果](06-tools_zh.md) | 查到工具、取得结果、停止运行 |
| 为已有 Skill 更换设备或模型 | [配置 Profile](07-skill_zh.md) → [组合与替换](08-composition_zh.md) | 新旧配置可分别启动，已有调用方继续使用原接口 |
| 交付一个可复用的节点 | [节点接口](02-node_zh.md) → [设备与运动](03-devices_zh.md) 或 [策略与评测](04-policy_zh.md) → [构建](05-build_zh.md) | 节点归档可在目标环境独立安装 |
| 从零开发并发布 Skill | [架构](01-architecture_zh.md) → [工具](06-tools_zh.md) → [Skill 组织](07-skill_zh.md) → [验收](09-validation_zh.md) → [发布](10-release_zh.md) | 第三方凭归档、公开依赖和文档复现一项任务 |

## 动手实验

[平面距离示例](../../../example/planar-distance/README_zh.md)用两个进程串起整个流程。Gateway 接收查询，计算节点返回两个偏移量对应的距离。Linux x86_64 主机和 CPU 即可完成。示例包含源代码、配置、打包脚本和自动校验，示范从本地文件安装。

```text
调用方  ── geometry.distance ──▶  Gateway  ── ToolMessage ──▶  计算节点
       ◀── distance_m = 5.0 ──            ◀── ToolResult  ──  (3, 4)
```

## 全部章节

| 章节 | 开发时要解决的问题 |
| --- | --- |
| [01 运行架构](01-architecture_zh.md) | 能力、节点、进程和制品分别由谁定义？ |
| [02 节点接口](02-node_zh.md) | 如何定义端口、数据语义和生命周期？ |
| [03 设备、感知与运动](03-devices_zh.md) | 如何接入相机、雷达、机器人、控制器和仿真？ |
| [04 策略与评测](04-policy_zh.md) | 如何对接推理模型、求解器和 Benchmark？ |
| [05 节点构建](05-build_zh.md) | 如何选择编译、冻结和宿主环境方案？ |
| [06 Gateway 与工具](06-tools_zh.md) | 如何注册、调用和停止一个能力？ |
| [07 Skill 组织](07-skill_zh.md) | 如何编写 manifest、Profile、任务说明和准备脚本？ |
| [08 组合与替换](08-composition_zh.md) | 如何从接线图定位一次换型涉及的文件？ |
| [09 验收与排障](09-validation_zh.md) | 如何验证交付物并定位故障？ |
| [10 登记与发布](10-release_zh.md) | 如何提交版本、准备审核证据并复验？ |
| [11 源码索引](11-sources_zh.md) | 各种实现和官方规则分别在哪里？ |

## 开发资料

- [节点接口表](templates/node-contract_zh.md)用于实现前对齐上下游。
- [发布验收单](templates/release-record_zh.md)随待审版本保存测试记录。

协议和命令以 [Core v1.2.0 开发指南](../README_zh.md) 为基线。仓库案例展示各自的工程选择，示例里的名称、端口、队列长度和超时值可随应用调整。

这份指南以本地开发和验证为主。资源登记与发布由平台管理员负责，开放范围见[贡献指南](../../../CONTRIBUTING_zh.md)。
