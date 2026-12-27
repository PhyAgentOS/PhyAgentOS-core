# Forge 配置参考

> 适用于 PhyAgentOS 1.2.0 与统一 Forge Gateway Tool API。

## 1. 配置位置与命名

默认配置为 `~/.PhyAgentOS/config.json`。`paos` CLI 按需读取；文件不存在时使用内置默认值。
Pydantic 模型接受 camelCase 与 snake_case；CLI 写入 camelCase。

根级 `runtime` 字段会被明确拒绝：

```text
legacy `runtime` configuration is unsupported; remove it
```

旧 Forge 执行选择器（`enabled`、`baseUrl`、`apiVersion`，含 snake_case 形式）同样被拒绝。
Runtime 选择与 Gateway URL 来自已安装 Skill manifest 与显式启动的 profile。

## 2. `resourceRegistry`

| JSON 字段 | 类型 | 默认值 | 约束与含义 |
|:----------|:-----|:-------|:-----------|
| `url` | string | `https://paos-resource-platform.dev.x-era.com` | HTTP(S) Resource Registry。`PAOS_RESOURCE_REGISTRY_URL` 覆盖它；空值只允许本地 Bundle 或显式静态索引。 |

这是唯一配置字段。超时、证据策略与任务设置由 Agent 宿主负责。Registry 仅在显式执行
`paos skill search/install/update` 或 `paos forge-node install` 时查询。启动 PAOS 不会隐式
下载 Skill。

```json
{
  "resourceRegistry": {
    "url": "https://paos-resource-platform.dev.x-era.com"
  }
}
```

## 3. Forge Tool API client

Core client 支持 Tool discovery/context 与 Query、Action、Session 传输路由：

```text
GET  /tools
GET  /tools/{tool_id}
GET  /tools/{tool_id}/context
POST /tools/{endpoint_id}/{operation}:invoke
GET  /invocations/{invocation_id}
GET  /invocations/{invocation_id}/result
POST /invocations/{invocation_id}/cancel
POST /invocations/{invocation_id}/stop
```

`invocation_id`、`attempt_id`、`tool_id`、`endpoint_id` 是不同身份。响应可能为 pending；
admission 或取消受理都不是完成。

## 4. Skill Runtime 控制

Skill Runtime 路径由 PAOS 数据路径 helper 管理，不增加额外配置字段。使用
`paos skill search/install/update/remove/list/inspect/start/status/logs/stop` 管理
Bundle 与 Runtime 生命周期，使用
`paos forge-node install/verify <skill-name> <node-id>` 管理独立锁定 Node。传
`--archive <path>` 可绕过 Registry 安装单独获取的 Node。

启动 profile 要求 `PATH` 中存在 Dora CLI（v0.4.1 与 `dora-message` v0.7.0 是当前 Forge
Skill 兼容基线），并校验必需二进制、资源、环境变量、Gateway `/tools` 以及启动 profile
解析出的 Tool 列表：存在 `profiles.<name>.required_tools` 时使用它，否则使用 manifest 级
`required_tools`。RuntimeManager 会按需启动本地 Dora 服务。活动 Runtime 的 manifest
`gateway_url` 是宿主使用的 Tool API URL。

## 5. 配置检查

```bash
paos skill list
paos skill inspect <skill-name>
paos skill status <skill-name>
```

`paos skill status` 核对持久 Runtime 状态与 Dora、Gateway 健康，不代替通过 Tool API client
进行的实时 Tool 检查。

## 后续阅读

- [用户手册](02-user-manual.md)
- [Core 开发者手册](03-developer-manual.md)
- [运行手册](../user_manual/README_zh.md)
- [Forge Tool API 接入契约](../forge/README_zh.md)
