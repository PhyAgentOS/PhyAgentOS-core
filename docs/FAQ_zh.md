# 常见问题（FAQ）

[English](FAQ.md) | [简体中文](FAQ_zh.md) · [返回主页](../README_zh.md)

<a id="resource-registry"></a>
## Skill 与 Node 下载应使用哪个资源服务？

Core v1.2.0 从 `https://paos-resource-platform.dev.x-era.com` 下载公开 Skill 与 Node Bundle。
为当前 shell 选择 Registry 时设置其 API origin：

```bash
export PAOS_RESOURCE_REGISTRY_URL=https://paos-resource-platform.dev.x-era.com
```

需要持久设置时，在 `~/.PhyAgentOS/config.json` 中使用 `resourceRegistry.url`。Core 先读取非空
的 `PAOS_RESOURCE_REGISTRY_URL`，再读配置文件，最后使用内置 URL。公开下载支持匿名访问。

安装包含 11 个 profile 的 LIBERO 发布并查看其运行要求：

```bash
paos skill install libero --version 0.3.9-ubuntu20.1
paos skill inspect libero
```

`--version` 会校验 Registry Bundle 的版本。若需复现 6 profile 的 quickstart，可从对应版本
Registry 条目的 `download_url` 下载归档后本地安装。
[LIBERO 0.3.4 Registry 条目](https://paos-resource-platform.dev.x-era.com/v1/skills/libero?version=0.3.4-ubuntu20.1) · [LIBERO 快速启动](../example/quickstart/libero-quickstart.md)

```bash
paos skill install ./libero-0.3.4-ubuntu20.1.tar.gz --local
```

<a id="configuration"></a>
## 配置示例在哪里？

在 `~/.PhyAgentOS/config.json` 中配置 Registry。[用户手册](zh/02-user-manual.md)

Core 写入 camelCase 键，也接受 snake_case 输入。`resourceRegistry.url` 是唯一字段；超时与
证据策略由 Agent 宿主负责。

```json
{
  "resourceRegistry": {
    "url": "https://paos-resource-platform.dev.x-era.com"
  }
}
```

`resourceRegistry.url` 可指向托管 Registry；安装时也可选择本地 Bundle 或静态包索引。用
`paos skill start` 显式启动 Skill。

<a id="session-memory"></a>
## 重启后如何恢复 Skill Runtime？

Runtime 状态按 Skill 持久化。读取保留的 Action 或 Session invocation 身份，再向 Gateway
查询，而不是重新提交。用以下命令查看 Runtime：

```bash
paos skill status <skill-name>
paos skill logs <skill-name>
```

未决 invocation 仍受保护，不得盲目重试。只有在操作者独立评估物理系统后，才使用
`paos skill stop <skill-name> --force`。

`reconcile` 只读取保留引用的 Gateway 状态。未决 invocation 仍受保护，不得盲目重试。只有在
操作者独立评估物理系统后，才使用 `paos skill stop <skill-name> --force`。

## 为什么 Dora 拒绝我的 Node？

当前 Forge Skill 兼容基线为 Dora CLI v0.4.1 与 `dora-message` v0.7.0。Dora v0.5.0 使用
message format v0.8.0，会在注册时拒绝这些 Node。停止不匹配的 coordinator/daemon，安装固定
版本 CLI，并用 `dora --version` 确认两个版本。
