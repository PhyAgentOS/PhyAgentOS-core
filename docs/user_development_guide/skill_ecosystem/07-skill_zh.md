# 07 · Skill 组织

[English](07-skill.md) | [简体中文](07-skill_zh.md) · [Skill 生态开发指南](README_zh.md)

把任务说明、部署清单和运行拓扑分开维护。Agent 读取 `SKILL.md`，Core 校验 `skill.yaml`，Dora 按所选 Profile 的 `dataflow.yaml` 启动各个进程。Gateway 读取自身配置，将工具名映射到端点。

## 目录组织

下面的 `skill/` 是开发目录。打包时使用其中的内容作为归档根。`archive-manifest.json` 由打包器生成。

```text
skill/
├── SKILL.md
├── skill.yaml
├── start.sh                         可选的启动前准备脚本
├── assets/                          可选的共用资源
└── profiles/
    └── cpu/
        ├── dataflow.yaml
        └── gateway.yaml
```

每个 Profile 目录存放这一分支的图和参数。共用的轻量资源集中到 `assets/`。节点归档、外部模型、视频、日志和登记材料单独管理。

## 写 manifest v2

以下是[完整示例](../../../example/planar-distance/skill/skill.yaml)的身份和配置部分。将它与同文件的 `artifacts` 段一起使用。

```yaml
manifest_version: 2
name: planar-distance
version: 0.1.0
description: Calculate planar distance from two offsets in metres.
skill_document: SKILL.md
gateway_url: http://127.0.0.1:19853
required_tools: [geometry.distance]
profiles:
  cpu:
    dataflow: profiles/cpu/dataflow.yaml
    startup_timeout_s: 60
    required_binaries: [gateway, distance_query]
    required_assets: [profiles/cpu/gateway.yaml]
    required_environment: [DISTANCE_PYTHON]
```

| 字段 | 设置方法 |
| --- | --- |
| `name`、`version` | 与登记身份、归档版本对应。`skill_document` 指向包内实际任务说明 |
| `gateway_url` | 与 Gateway 监听地址、端口和调用方可达地址一致 |
| `required_tools` | 顶层列出至少一个工具。Profile 省略该字段时继承，填写时用非空列表整组替换。有效列表同时决定就绪检查和 AgentTask 的工具白名单 |
| `dataflow`、`required_assets` | 路径相对归档根目录。每个引用的配置和静态资源都应随包可读 |
| `required_binaries` | 列举该图使用的入口文件名。每个入口由一个确定的 Node 锁提供 |
| `required_environment` | 调用者在启动前提供的环境变量名。Core 检查变量有值，节点另行检查路径、权限和格式 |
| `environment` | Profile 提供给节点的字符串键值，例如 `{BP_VARIANT: "MIX"}`。敏感值交给部署环境管理 |
| `startup_timeout_s` | 按设备连接、模型加载、注册和数据就绪的实测时间设定 |

Core 对清单字段执行严格校验。将自定义的模型参数写入独立配置文件，平台展示信息写入登记表单。

### 绑定节点制品

`artifacts.nodes` 下每一项提供 `artifact_id`、`version`、`platform`、`arch`、`artifact_type`、`entrypoint` 和 `sha256`。版本和摘要取自指定制品。锁的键供 `paos forge-node` 使用，`entrypoint` 用于运行目录。一个 Skill 内的入口名保持唯一。

- `resolver: local` 用于本地联调。可逐项用 `--archive` 装入锁定的 Node。
- `resolver: registry` 通过已登记制品解析缺少的依赖。`paos skill install ... --local` 指定 Skill 归档来源，Node 仍按解析配置处理。
- Core 在准备运行环境时核对 Skill 的节点锁，再按 Profile 的 `required_binaries` 创建可执行入口。维护多分支时应检查所有锁的可获得性。

### 定位运行文件

数据流的 `path` 可写成 `${FORGE_RUNTIME_BIN}/distance_query`。Core 渲染的占位符还包括 `${PAOS_SKILL_ROOT}`、`${PAOS_SKILL_NAME}`、`${PAOS_SKILL_VERSION}`。同一 Profile 目录中的普通配置文件可以通过 `args: --config gateway.yaml` 引用。跨目录资源可使用 `${PAOS_SKILL_ROOT}/assets/...` 指定。

## 写给 Agent 的 SKILL.md

明确触发场景、参数来源、执行顺序、成功判据、异常恢复和资源回收。可直接复制[示例任务说明](../../../example/planar-distance/skill/SKILL.md)并替换身份与正文。以下是说明头的写法。

```yaml
---
name: planar-distance
description: Compute the straight-line distance from two planar offsets in the same frame.
metadata: {"PhyAgentOS":{"always":false,"requires":{"runtime":["planar-distance"]}}}
---
```

正文用工具名描述行为。以距离查询为例，写明坐标系和单位，要求先检查上下文，读取 `distance_m` 后带单位回答。评测型 Skill 还要写出目录选择、会话 ID、停止顺序、结果文件和指标口径。

## 准备权重与外部资源

需要预先准备资源时，在根目录加入 `start.sh`。Core 在启动数据流前通过 Bash 子进程调用，两个位置参数分别为 Skill 名和版本。以下片段演示只读检查，适用于另行声明 `MODEL_DIR` 的模型 Profile。

```bash
#!/usr/bin/env bash
set -eu
profile_dir="$PAOS_SKILL_ROOT/profiles/$PAOS_SKILL_PROFILE"
test -r "$profile_dir/model.yaml"
test -d "${MODEL_DIR:?Set MODEL_DIR before starting the Skill}"
printf 'Preparing %s %s (%s)\n' "$1" "$2" "$PAOS_SKILL_PROFILE"
```

脚本通过 `PAOS_SKILL_ROOT` 和 `PAOS_SKILL_PROFILE` 定位资源，通过 `PAOS_HOOK_PYTHON` 调用 Core 所在解释器。模型专属依赖使用声明的独立环境。脚本内的 `export` 仅在子进程内生效，传给节点的参数应由 Profile、节点配置或显式的外部文件提供。

下载类脚本按版本校验缓存，先写临时文件，验证摘要后再切换到正式路径。重复执行时复用已验证资源。准备失败返回非零状态并报告缺少的文件或权限。

参考 [Core 开发说明](../README_zh.md)与[运行环境生成代码](../../../PhyAgentOS/skill_runtime/installer.py)。下一步[组装数据流](08-composition_zh.md)。
