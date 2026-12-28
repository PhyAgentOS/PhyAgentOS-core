# 09 · 验收与排障

[English](09-validation.md) | [简体中文](09-validation_zh.md) · [Skill 生态开发指南](README_zh.md)

验收目标是让另一位开发者凭公开材料，在声明的环境中重现一次任务。使用独立测试账号、容器或虚拟机，记录系统版本和设备条件。每轮测试绑定同一个归档和 Profile。

## 先运行已有 Skill

选择与 Skill 制品匹配的操作系统和硬件。使用本指南的 Core 版本及 Forge 1.x 制品时，可以在新的工作目录中准备运行环境。

```bash
python3.11 -m venv .venv
source .venv/bin/activate
python3 -m pip install PhyAgentOS-ai==1.2.0 dora-rs-cli==0.4.1 dora-rs==0.4.1
paos --version
dora --version
```

按 [Core 用户手册](../../zh/02-user-manual.md)核对 `dora-cli 0.4.1` 和 `dora-message 0.7.0`。`dora-rs-cli` 提供命令行程序，`dora-rs` 提供 Python 节点接口。各节点声明的外部模型、设备 SDK 和专用环境按其说明准备。

在配置了 Registry 的终端中先用 `paos skill search` 查找目标。将 `SKILL`、`VERSION`、`PROFILE` 分别设为公开条目的资源名、版本和配置名。

```bash
paos skill search "$SKILL"
paos skill install "$SKILL" --version "$VERSION"
paos skill inspect "$SKILL"
paos skill start "$SKILL" --profile "$PROFILE"
paos skill status "$SKILL"
```

确认 Profile、Dora flow、Gateway 和所有要求的 Tool context 就绪。接下来依据该 Skill 的 `SKILL.md` 完成一个任务，核对结果后执行 `paos skill stop "$SKILL"`。本地开发可直接使用[示例的本地安装流程](../../../example/planar-distance/README_zh.md)。

## 验收自己的归档

### 1. 构建与静态检查

在有 Core 源码和打包依赖的工作区，令 `CORE_DIR` 指向匹配版本的源码根，`SOURCE` 指向含 `skill.yaml` 的目录。输出目录放在源码树外。

```bash
python3 "$CORE_DIR/scripts/package_skill.py" "$SOURCE" --output-dir dist/skills
archive="dist/skills/$SKILL-$VERSION.tar.gz"
tar -tzf "$archive"
sha256sum "$archive"
wc -c < "$archive"
```

[官方打包器](../../../scripts/package_skill.py)生成 `archive-manifest.json`，列出其余普通文件的路径、大小和 SHA-256，并复核归档。核对根目录文件、声明的 Profile、节点锁和下载资源。检查发布目录仅包含运行所需文件。

### 2. 在新环境验证安装

```bash
paos skill install "$archive" --local
paos forge-node verify "$SKILL" "$NODE_ID"
paos skill inspect "$SKILL"
paos skill start "$SKILL" --profile "$PROFILE"
paos skill status "$SKILL"
```

`NODE_ID` 取 `artifacts.nodes` 的键，每个锁各验证一次。使用本地节点时，先执行 `paos forge-node install "$SKILL" "$NODE_ID" --archive "$NODE_ARCHIVE"`，再执行 `verify`。切换到开发目录之外运行测试，记录冷启动耗时和首次真实请求的结果。

### 3. 验证功能与恢复

| 层级 | 实验 | 通过依据 |
| --- | --- | --- |
| 发现 | 检查 `/tools` 和每个 `/tools/{tool_id}/context` | 工具、语义、端点和就绪条件符合声明 |
| 正常任务 | 选择有明确预期的输入 | 结果字段与现场观测、仿真或参考计算吻合 |
| 异常输入 | 缺参数、错类型、越界 | 返回可识别错误，设备保持约定状态 |
| 生命周期 | 越过一次租约再次请求，执行停止、重启和重复任务 | 能续租、旧状态已清理、资源可重新取得 |
| 取消和恢复 | 对支持的动作或会话请求取消或停止 | 跟踪到结束并核对实际效果，保留执行记录 |
| Agent 编排 | 让已配置的 Agent 按任务说明执行 | 任务绑定、工具顺序、输出和业务判据可追溯 |
| 公开安装 | 在新的运行目录按公开名称安装 | 版本、归档摘要、Profile 和结果与送审版本一致 |

例如平面距离的 Agent 验收，可在已完成模型配置并启动示例的环境中执行以下命令。检查工具记录中是否调用 `geometry.distance`，再检查回答的数值与单位。

```bash
paos agent -m "使用 planar-distance 查询同一坐标系中 dx_m 为 3、dy_m 为 4 的平面距离，报告工具返回值及单位。"
```

### 4. 收尾与留证

```bash
paos skill logs "$SKILL"
paos skill stop "$SKILL"
paos skill status "$SKILL"
```

记录停止状态、调用终态、释放的设备或会话、最终任务结果和证据位置。多 Profile 按分支填写[发布验收单](templates/release-record_zh.md)。

## 按症状定位

| 症状 | 首先核对 | 处理路径 |
| --- | --- | --- |
| 安装提示摘要错误 | 当前下载内容的 SHA、大小与对应锁 | 从原始发布条目重新取包。内容变更时重新构建并升级版本 |
| `unavailable binaries` | `required_binaries`、`entrypoint`、归档根结构 | 核对入口名和可执行位，逐项运行 `forge-node verify` |
| `starting` 持续很久 | `start.sh`、模型缓存、Dora 日志 | 区分下载、模型加载和首帧等待，依据测量值调整超时 |
| `ModuleNotFoundError` 或共享库加载失败 | 启动器选中的解释器、冻结目录、glibc 与驱动 | 按[构建路线](05-build_zh.md)复查声明依赖，在新缓存中触发真实调用 |
| Gateway 可达，工具缺失 | 端点 ID、操作名、双向端口、注册回执 | 逐条检查 `providers` 与 `specs`，观察续租 |
| 工具存在，context 待就绪 | `requirements`、相机帧、关节状态、策略会话 | 按缺失项追查上游节点和时间戳 |
| 第二回合动作异常 | 指令、回合 ID、帧序和动作块缓存 | 等待重置回执，复测跨回合迟到帧 |
| 运行停止受阻 | AgentTask、活动 Action、Session 所有权 | 先取结果或结束所属会话，完成任务收尾后再次检查 |

下一步[准备登记与发布](10-release_zh.md)。
