# PhyAgentOS 用户手册

[English](../en/02-user-manual.md) · [文档索引](../README_zh.md)

> 文档版本：1.2.0。

## 1. 安装与初始化

PhyAgentOS 支持 Python 3.11 与 3.12。Forge Gateway、Dora、机器人驱动、仿真资源与锁定 Node
制品在具体 Skill 需要时独立部署。

```bash
git clone https://github.com/PhyAgentOS/PhyAgentOS-core.git
cd PhyAgentOS-core
python -m pip install -e .
```

开发环境：

```bash
python -m pip install -e ".[dev]"
pytest
ruff check PhyAgentOS tests
```

默认配置为 `~/.PhyAgentOS/config.json`，当前只有 `resourceRegistry.url` 一个字段。CLI
按需读取配置；文件不存在时使用内置默认值。

### 托管 Skill profile 所需的 Dora CLI

搜索 Skill 或执行 `paos skill install` 不需要 Dora。`paos skill start` 需要主机安装 Dora，
因为 RuntimeManager 使用 `dora` 命令管理所选 profile。PhyAgentOS 1.2.0 使用 Dora CLI
v0.4.1 与 `dora-message` v0.7.0 作为 Forge Skill 兼容基线，请固定该版本以保证可复现部署。

Linux 或 macOS 使用带版本号的官方安装脚本：

```bash
curl --proto '=https' --tlsv1.2 -LsSf \
  https://github.com/dora-rs/dora/releases/download/v0.4.1/dora-cli-installer.sh | sh
```

Windows PowerShell：

```powershell
powershell -ExecutionPolicy ByPass -c "irm https://github.com/dora-rs/dora/releases/download/v0.4.1/dora-cli-installer.ps1 | iex"
```

已有 Rust 工具链时：

```bash
cargo install dora-cli --version 0.4.1 --locked
```

安装器修改 `PATH` 后请打开新 shell，再验证：

```bash
dora --version
# dora-cli 0.4.1
# dora-message: 0.7.0
```

RuntimeManager 只验证命令接口，不强制语义版本，也不会自动升级 Dora。CLI、coordinator、
daemon 与锁定的 Skill Node 必须保持在兼容的协议代际。Dora v0.5.0 使用 message format
v0.8.0，会拒绝当前发布的 Forge Node。

## 2. 配置 Registry

配置以 camelCase 序列化，也接受 snake_case。根级 `runtime` 字段与旧 Forge URL 选择器会被
拒绝；Gateway URL 只来自活动的 Skill manifest。当前 schema 只有一个字段：

```json
{
  "resourceRegistry": {
    "url": "https://paos-resource-platform.dev.x-era.com"
  }
}
```

Registry URL 也可通过 `PAOS_RESOURCE_REGISTRY_URL` 提供；空值表示只允许本地 Bundle 或显式
静态索引。启动 PAOS 不会隐式下载 Skill。

## 3. 安装并运行 Skill Runtime

使用已配置的 Registry 或 schema-v3 静态包索引：

```bash
paos skill search <skill-name>
paos skill install <skill-name>
# 或：paos skill install <skill-name> --index /path/to/index.json
# 或：paos skill install /path/to/<skill-name>-<version>.tar.gz --local

paos skill list
paos skill inspect <skill-name>
paos skill start <skill-name> --profile <profile>
paos skill status <skill-name>
```

`install` 在原子替换 Skill 前校验归档大小、SHA-256、内嵌文件清单、manifest v2 与锁定
Node。Registry 缺少重复摘要字段时，已验证的 Skill lock 提供 Node 摘要；下载前解析 Node
大小。

Dora 启动前，Bundle 可按 `bash <bundle>/start.sh <skill-name> <skill-version>` 执行
`start.sh` 并继承终端 stdio。此类 Bundle 要求 `PATH` 中存在 Bash；Bash 缺失或 hook 非零
退出会记录 `failed` 并阻止 Dora 启动。hook 成功后，PAOS 启动命名 Dora profile，并检查
Gateway `/tools` 与全部 required Tool context。同一 Skill 的重叠生命周期变更会被立即拒绝。
用 `paos skill logs <skill-name>` 查看生命周期输出，用 `paos skill stop <skill-name>` 停止。

Node 制品可独立管理：

```bash
paos forge-node install <skill-name> <node-id>
# 或安装独立获取的本地归档
paos forge-node install <skill-name> <node-id> --archive /path/to/<node>.tar.gz
paos forge-node verify <skill-name> <node-id>
```

具体 Forge Skill、Node、模型与仿真资源独立分发，仅在需要时安装。

## 4. 启动托管 Runtime

在 Agent 宿主使用已安装机器人 Skill 前，先启动托管 Skill Runtime/Gateway。
`paos skill start` 会检查 Dora CLI，并在本地 coordinator 与 daemon 未就绪时启动它们。

```bash
paos skill start <skill-name> --profile <profile>
paos skill status <skill-name>
```

Agent 宿主只从显式启动的 Skill manifest 获取 Gateway URL，然后通过 Forge Tool API 使用
Tool context、Query 以及 Action/Session 路由。

## 5. 检查 Tool context

调用 Tool 前先读取 Tool context，获取 ToolSpec 及实时 binding、readiness、endpoint 状态与
机器人 frame 信息。调用方必须使用准确的 input schema，不能猜测 frame 或单位约定。

活动 Skill 工作流声明允许的 Tool ID 及其 Query、Action 或 Session 语义。不要用相似但不在
binding 中的 Tool 替代。

## 6. Query、Action 与 Session

诊断 Query 与任务绑定 Query 使用同一套 Tool API。Action 与 Session 返回异步 invocation：

1. 读取 Tool context，确认语义与 readiness。
2. 使用声明的参数调用 Endpoint operation。
3. 按返回的 `invocation_id` 核对每个异步 invocation；unknown admission 后不得自行编造或重试。
4. 通过 Session stop 路由停止自己拥有的 Session。

admission、pending 结果与取消受理都不是完成。物理效果不确定时，先检查真实状态，再判断是否
可以继续动作。

## 7. 取消与 unknown 结果

取消请求只确认控制消息已处理。继续检查 status/result，直到 Gateway 返回已知终态。`unknown`
与本地超时是记账终态，但不证明物理已停止。

存在未决 invocation 或 Session 时，Runtime 停止仍受保护，除非操作者明确使用 `--force`。

## 8. 持久化与保留

```text
~/.PhyAgentOS/
├── skills/<skill>/
├── cache/
├── forge_runtime/
├── run/skills/<skill>.json
└── logs/skills/
```

PAOS 停止后备份 Runtime 状态与生命周期日志。宿主自己的任务记录与 artifact 目录遵循宿主的
数据策略。

## 9. 故障排查

| 现象 | 检查 |
|:-----|:-----|
| Registry URL 被拒绝 | 将 `resourceRegistry.url` 或 `PAOS_RESOURCE_REGISTRY_URL` 设为 HTTP(S) URL。 |
| Skill 无法安装 | 确认 Bundle 含 size 与 SHA-256、每个 Node lock 含 SHA-256，且 Registry/索引中的 Node 有大小和直接下载地址。 |
| Skill 无法启动 | 运行 `paos skill status` 与 `paos skill logs`，检查 Dora、dataflow 路径、资源、Node 与 Gateway `/tools`。 |
| Dora 报 v0.7.0 与 v0.8.0 不匹配 | 停止不匹配的 coordinator/daemon，安装 Dora CLI v0.4.1，确认 `dora-message: 0.7.0` 后重试。 |
| Action 结果 pending | 使用同一 `invocation_id` 继续核对 status/result。 |
| Action 结果 unknown | 检查 Gateway、Dora 与物理状态；不要盲目重试。 |

## 后续阅读

- [Forge 配置参考](04-forge-configuration-reference.md)
- [运行手册](../user_manual/README_zh.md)
- [Forge Tool API 接入契约](../forge/README_zh.md)
