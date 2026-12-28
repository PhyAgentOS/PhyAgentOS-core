# PhyAgentOS 文档

[English](README.md) | [简体中文](README_zh.md)

**PhyAgentOS Core v1.2.0 · 2026-11-22**

用户手册介绍安装、Forge 工具调用与 Skill 运行恢复。开发者可从
[TrackB 总览](user_development_guide/track_b/README_zh.md)选择扩展方式，再用
[Piper X 示例](user_development_guide/PIPER_X_DEMO_zh.md)接入自己的机械臂。源码评审及资源登记
流程见[贡献指南](../CONTRIBUTING_zh.md)。

## 核心手册

1. [框架介绍](zh/01-framework-introduction.md)：项目定位、控制面边界、执行与身份、生命周期及实现范围。
2. [用户手册](zh/02-user-manual.md)：安装、Forge 与 Registry 配置、Skill/Node 命令、Runtime 生命周期与排障。
3. [Core 开发者手册](zh/03-developer-manual.md)：Tool API client、Skill Runtime、Registry、安装与测试。
4. [Forge 配置参考](zh/04-forge-configuration-reference.md)：配置字段、Tool API 路由与 Skill Runtime 控制。

## 专题手册

- [版本动态与 v1.x 使用指南](releases_zh.md)：`v2.0.0` 预览版定位与不足、历史 News / 版本亮点，以及继续使用 `v1.2.0` 的安装方式（配合 [CHANGELOG](../CHANGELOG.md)）。
- [MuJoCo Quickstart](quickstart-mujoco_zh.md)：安装仿真 Skill、控制关节与末端位姿，以及停止与恢复。
- [FAQ](FAQ_zh.md)：资源服务、配置示例与运行恢复。
- 选择 RoboTwin、LIBERO、CALVIN 的策略配置，使用 RoboDojo π0.5 开发包，查阅评测口径与历史结果。[Benchmark Skill 指南](benchmarks.md#benchmark-skills)
- [运行手册](user_manual/README_zh.md)：上线前检查、启动顺序、核对、取消、重启恢复、备份与故障分层。
- [Docker 部署指南](user_manual/DOCKER_zh.md)：`paos` Forge/Skill CLI 的 Docker 镜像。
- [Skill 生态开发指南](user_development_guide/skill_ecosystem/README_zh.md)涵盖设备与策略接入、依赖交付、多配置编排和本地验证。
- [Bundle 与 Tool 接入参考](user_development_guide/README_zh.md)：ToolSpec 与 manifest v2 示例、启动 hook、Bundle 打包、本地闭环及接口一致性检查。
- [Forge Tool API 接入契约](forge/README_zh.md)：Query/Action/Session、ToolInvocation、证据与 Skill Runtime 契约。
- [TrackB 框架说明](user_development_guide/track_b/README_zh.md)。
- [Piper X 二次开发 demo](user_development_guide/PIPER_X_DEMO_zh.md)。

## 推荐阅读路径

| 目标 | 建议路径 |
|:-----|:---------|
| 理解 Forge 执行边界 | [框架介绍](zh/01-framework-introduction.md) → [Forge 接入契约](forge/README_zh.md) |
| 安装并运行 `paos` CLI | [用户手册](zh/02-user-manual.md) → [配置参考](zh/04-forge-configuration-reference.md) |
| 负责长期运行 Runtime | [运行手册](user_manual/README_zh.md) |
| 用 Docker 快速部署 | [Docker 部署指南](user_manual/DOCKER_zh.md) |
| 在 Gateway 增加新机器人动作 | [TrackB 开发手册](user_development_guide/track_b/SKILL_DEVELOPMENT_zh.md) → [节点协议](user_development_guide/track_b/PROTOCOLS_zh.md) |
| 开发、打包并提交 Forge Skill | [TrackB Skill 开发](user_development_guide/track_b/SKILL_DEVELOPMENT_zh.md) → [Bundle 参考](user_development_guide/README_zh.md#5-打包发布与本地闭环) |
| 修改 Tool API client 或 Runtime | [Core 开发者手册](zh/03-developer-manual.md) → [Forge 接入契约](forge/README_zh.md) |

## 文档分工

- Core 开发者手册维护模块、Tool API client、安装、Runtime 与测试。
- Forge Tool API 契约统一维护 HTTP 路由、身份和 invocation 语义。
- TrackB 维护节点协议、源码目录、组装关系和三种 Skill 开发流程。
- Bundle 与 Tool 接入参考维护 schema、manifest、启动 hook、打包和接口一致性检查。
- 运行与 Docker 手册维护部署和运行步骤。

## Runtime 与兼容边界

PAOS 通过 `/tools` 与 `/invocations` 支持 Query、Action 和 Session。物理执行由 Gateway
ToolInvocation 与 ToolEndpoint 拥有。Skill Runtime 管理 manifest v2 Bundle 及命名 Dora
profile，与已移除的 Markdown 队列 Runtime 不同。Registry 下载显式进行并校验摘要。
