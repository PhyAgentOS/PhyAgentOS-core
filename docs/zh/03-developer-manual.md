# PhyAgentOS Core 开发者手册

[English](../en/03-developer-manual.md) · [文档索引](../README_zh.md)

> 文档版本：1.2.0。

本手册说明 Core 实现：Forge Tool API client、Skill/Node 安装、Runtime 管理、配置与测试。
机器人、Node 与 Skill 开发请从 [TrackB 框架说明](../user_development_guide/track_b/README_zh.md)
开始；路由、身份与生命周期语义以 [Forge Tool API 契约](../forge/README_zh.md)为准。

## 1. 开发约束

1. 机器人执行只有一条物理路径：`ForgeToolClient → Gateway Tool API → ToolEndpoint`。
2. PAOS 负责 Skill 安装、Runtime 生命周期与 Tool API client，不直接执行机器人。
3. `tool_id`、`endpoint_id`、`invocation_id`、`attempt_id` 必须保持区分。宿主可以增加
   task/revision 标识，但不能把它们当作 Gateway 身份的别名。
4. Forge ToolResult 与 invocation 事件是权威执行事实。
5. Action/Session admission、cancel/stop 受理、timeout 与 `unknown` 都不证明物理已停止。
6. Runtime 制品仅在完成有界归档与摘要校验后安装。
7. 内嵌 Agent loop、模型 Provider、聊天频道与消息网关不在范围内。

## 2. 模块地图

| 模块 | 职责 |
|:-----|:-----|
| `cli/commands/` | `paos agent`、`paos skill` 和 `paos forge-node` 的命令实现 |
| `forge/tool_client.py` | 严格异步 HTTP client 与响应校验 |
| `config/` | 配置 schema、加载与实例数据路径 |
| `skill_runtime/manifest.py` | manifest v2 校验 |
| `skill_runtime/archive.py` | 安全解包与文件清单校验 |
| `skill_runtime/installer.py` | 事务式 Skill/Node 安装、删除与环境构建 |
| `skill_runtime/registry.py` | Registry client、静态索引与下载缓存 |
| `skill_runtime/manager.py` | Dora Runtime 启动、状态、停止与日志 |
| `skill_runtime/state.py` | 按 Skill 的 Runtime 状态与原子替换 |
| `skill_runtime/integration.py` | 活动 Runtime 发现与 Tool client 桥接 |
| `utils/` | 公共工具 |

## 3. Forge Tool API client

`ForgeToolClient` 只接受 `ok=true` 且 `data` 为对象的 JSON envelope。错误保留 HTTP 状态、
error code、retryability 与返回的 invocation 身份。

```python
from PhyAgentOS.forge.tool_client import ForgeToolClient

async with ForgeToolClient(gateway_url) as client:
    context = await client.get_tool_context("sim.move_eef")
    result = await client.invoke_query(
        "mujoco-piper",
        "sim.get_robot_info",
        arguments={},
        caller_id="paos:diagnostic:example",
    )
```

路由、响应码与 pending/cancel/stop 语义见 [Forge Tool API 契约](../forge/README_zh.md)。
client 实现应遵循该契约，不要在此处另立路由定义。

路径组件会做百分号编码。admission 必须包含非空 `invocation_id`；Action 还需要
`attempt_id`。timeout 形成 unknown record，恢复时绝不重复 POST。

## 4. Tool context 与调用

诊断 Query 与任务绑定调用使用相同 HTTP 方法。宿主应在调用前读取 Tool context，按声明的
schema 校验参数，并保留返回的 invocation 身份。Tool wrapper 不得编造 Gateway 身份或结果。

公开 tool 目录与语义见 [API 契约](../forge/README_zh.md#6-agent-tools)。宿主侧的任务聚合、
证据策略与语义验证属于宿主，不属于本 Core。

## 5. Skill 与 Node 安装

Manifest 字段、Node 归档布局与启动 hook 环境见
[Bundle 与 Tool 接入参考](../user_development_guide/README_zh.md#4-构建-manifest-v2-skill-bundle)。
Core 在 `skill_runtime/manifest.py`、归档校验器与安装器中实现这些契约。

归档校验拒绝绝对路径或穿越路径、超出支持范围的链接、重复/冲突路径、超大文件、解包上限
违规、缺失清单条目与摘要不匹配。Skill/Node 安装器先 staging 并校验，再原子替换目标并支持
rollback。

Registry 缺少重复摘要字段时，已验证的 Skill lock 提供 Node 摘要。下载前从 Registry 元数据
或直接下载端点解析 Node 大小；存在的 Registry 摘要必须与 lock 一致。

## 6. Runtime 管理

RuntimeManager：

1. 解析已安装 Skill 与 profile；
2. 在不修改已安装 Node 的前提下物化锁定环境，摘要覆盖 dataflow 精确路径及其旁每个常规文件
   的 SHA-256；
3. 检查 Dora CLI、dataflow、必需文件与环境；
4. 拒绝复用已被非托管进程占用的 Gateway 地址；
5. 持久化 `starting`，并执行可选 Bundle start hook：
   `bash <bundle>/start.sh <name> <version>`，继承 stdio；
6. 检查本地 Dora 服务，必要时执行 `dora up`，再启动命名 flow；
7. 等待 flow、`GET /tools` 与全部 required Tool context；
8. 持久化 running/failed/stopped 状态与生命周期日志。

Dataflow 渲染解析 `FORGE_RUNTIME_BIN`、`PAOS_SKILL_ROOT`、`PAOS_SKILL_NAME` 与
`PAOS_SKILL_VERSION`；两个 Skill 身份值也会注入 Dora 进程环境。启动、停止、Skill
安装/更新提交与删除共用按 Skill 的非阻塞跨进程锁。锁证明启动进行中时，状态保持
`starting`；无锁的陈旧 `starting` 会正常核对。

当前 Forge Skill 兼容基线为 Dora CLI v0.4.1 与 `dora-message` v0.7.0。RuntimeManager 要求
兼容的命令行为，但不强制精确语义版本；操作者必须避免复用不匹配的 coordinator/daemon。
Dora 是主机运行前提，不是 Python 依赖，也不属于 Skill Bundle。

存在被追踪的非终态 invocation、Session 或 task binding 时，正常 stop 会被拒绝。Force stop
记录 audit event，且不改变执行事实。

## 7. Registry 与可用性

制品进入缓存前必须有预期大小与 SHA-256；静态索引直接提供两者。续传下载在安装前会再次
校验。Registry URL 为空时只允许本地 Bundle 或显式静态索引；
`PAOS_RESOURCE_REGISTRY_URL` 覆盖 `resourceRegistry.url`。

`discover_active_runtime` 核对持久状态、Dora flow、Gateway 健康与 required Tool context。
同一时间最多一个活动 Runtime，活动 manifest 是 Gateway URL 的唯一来源。公开 Registry 查询
按名称进行；CLI 请求的版本在 Node 解析前与下载的 Skill manifest 校验，而不是拼入 URL。

## 8. 扩展流程

机器人/模型配置、新 profile 或新 Node 请遵循
[TrackB 三种扩展方式](../user_development_guide/track_b/SKILL_DEVELOPMENT_zh.md)与
[Piper X 示例](../user_development_guide/PIPER_X_DEMO_zh.md)。

Core 改动应只在能力确实需要时扩展现有通用 client 或 installer。保持 API 契约，并在受影响的
实现边界增加聚焦回归。不要增加另一条通往 Dora 的执行路径。

## 9. 测试门禁

```bash
ruff check PhyAgentOS tests
python -m compileall -q PhyAgentOS tests
pytest -q
```

测试应覆盖响应契约、Session 所有权、pending/cancel/stop/timeout/unknown 语义、归档攻击、
事务 rollback、Registry 校验以及 Runtime 健康/停止。具体硬件/仿真测试以独立安装的匹配制品
与可用 Dora 为前提。

## 后续阅读

- [Forge Tool API 接入契约](../forge/README_zh.md)
- [Bundle 与 Tool 接入参考](../user_development_guide/README_zh.md)

## Node 开发参考

- [TrackB 框架说明](../user_development_guide/track_b/README_zh.md)
- [Piper X MuJoCo 开发示例](../user_development_guide/PIPER_X_DEMO_zh.md)
