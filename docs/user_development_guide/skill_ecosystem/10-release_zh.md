# 10 · 登记与发布

[English](10-release.md) | [简体中文](10-release_zh.md) · [Skill 生态开发指南](README_zh.md)

先登记被依赖的 Node，取得可公开解析的精确制品，再构建引用这些制品的 Skill。根据[贡献指南](../../../CONTRIBUTING_zh.md)，开发者负责本地验证与材料交付，平台管理员负责资源登记与发布。以下页面操作面向有相应权限的维护者。

## 1. 登记 Node

开发者准备 [Node 归档](05-build_zh.md)、源码地址、构建说明、运行依赖和最小复现步骤。管理员在「开发工作区 → 登记资源」选择 Node，并核对以下信息。

| 字段 | 填写内容 |
| --- | --- |
| `name`、`version` | 稳定的资源名称和本次版本 |
| `display_name` | 可选中文展示名，最多 80 字 |
| `node_type` | 设备和外部接口选 `adapter`，内部算法选 `operator`，Benchmark 等选 `other` |
| `repository` | 平台发布制品的仓库名，新仓库分别使用 `adapter-*`、`operator-*`、`other-*`。后续版本沿用已绑定仓库 |
| `github_url` | 源码仓库根地址，格式为 `https://github.com/<owner>/<repository>`。具体提交记录在构建说明里 |
| `artifact_id` | 该制品的唯一 ID，为新制品分配新 ID |
| `platform`、`arch` | 构建和实测的系统与架构，例如 `linux`、`x86_64` |
| `artifact_type`、`entrypoint` | 与归档结构一致的类型和可执行入口名 |

创建草稿，选择完整 `tar.gz`，点击「上传并挂接」。核对页面返回的整包 SHA-256 与本地摘要，提交技术校验。Node 的运行说明应覆盖首次有效输出、依赖来源和停止方式。通过审核并完成制品发布后，再把平台可解析的锁写入 Skill。

**命名示例**  源码可以位于 [sxshco/operator-openpi-runner](https://github.com/sxshco/operator-openpi-runner)，平台发布仓库为 [PhyAgentOS/operator-openpi-runner](https://github.com/PhyAgentOS/operator-openpi-runner)，入口为 `openpi_infer`。注册时分别核对源码、制品与包内入口。

## 2. 准备 Skill 与运行证据

1. 在 `skill.yaml` 中固定 `name`、`version`、Profile 和所有 Node 锁。公开依赖采用 `resolver: registry`。从实际登记条目复制制品 ID 与整包摘要。
2. 使用官方脚本打包。归档根直接包含 `skill.yaml`、`SKILL.md`、`archive-manifest.json` 和所需的目录与资源。清单覆盖除清单自身以外的每个普通文件。登记表、上传回执、视频和测试记录放在包外。
3. 在兼容环境安装此次生成的归档，执行[完整验收](09-validation_zh.md)。录制能识别任务输入、执行过程和成功结果的视频，清理画面里的密钥、账号与敏感信息。
4. 管理员在页面选择 Skill，名称、版本与包内一致。描述写明完成的任务、输入和输出。展示名可选。标签可选 `atomic`、`long_horizon`、`simulation`、`real_robot`。`profile_labels` 使用实际 Profile ID 作为键。
5. 创建草稿并挂接原包。点击「绑定成功运行视频」，填写实际 Profile、Core 版本、运行环境、任务目标和成功说明。上传与该整包 SHA-256 对应的视频，再提交技术校验。

**成功说明写法**  用一次可复查的输入和观测结果表达目标达成情况。例如“选择 cpu，提交同一坐标系下的 3 米与 4 米偏移，工具返回 5.0 米，与参考计算一致”。评测任务写明实际样本数、执行终态和指标来源。

## 3. 跟踪审核

| 当前状态或结论 | 代表的进度 | 开发者操作 |
| --- | --- | --- |
| `draft` | 已创建稿件 | 保存稿件 ID 和当前 revision，挂接材料 |
| `validating` | 平台检查完整性、结构和相关材料 | 查看校验结果并定位具体文件 |
| `pending_review` | 等待当前 revision 的本地运行审核 | 保留确切原包、使用条件与可复现步骤 |
| `environment_unsupported` | 审核环境与声明的目标条件存在差异 | 对照系统、硬件、驱动和宿主依赖，转到匹配环境复验 |
| `fail` | 审核发现可复现的问题 | 按错误记录修正交付物和说明，提交新 revision |
| `pass` | 本次运行审核通过 | 跟踪批准和发布任务 |
| `published` | 正式版本已发布 | 公开检索、回读制品、复验安装 |

技术校验针对文件和声明，运行审核验证能力和任务效果。原包或元数据变化后按最新 revision 再次校验。更换 Skill 归档后，用新包重新运行并绑定对应视频。

## 4. 核实公开交付

从公开目录检索版本，下载后核对 SHA-256 和字节数。用独立环境通过 Registry 安装 Skill，逐个验证 Node、启动目标 Profile、复现一项任务并停止。把公开安装结果记入[发布验收单](templates/release-record_zh.md)。

已发布版本保留原始内容。升级 Node 时先登记新制品，再发布引用新锁的 Skill 版本。保留上一版归档和对应的锁，以便用已验证的版本恢复运行。
