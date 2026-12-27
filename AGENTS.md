# PhyAgentOS 项目约定

## 项目目标

将 pi 整合进 PhyAgentOS Core，作为内置 Agent 的底座，并在 Core 内逐步改造。

## 范围边界

- 做：pi 源码放在 `PhyAgentOS/agent/`。
- 做：保留 `PhyAgentOS/forge/`（Forge Gateway 调用）和 `PhyAgentOS/skill_runtime/`（Skill 安装与运行时管理），作为 PhyAgentOS 自有的 Forge 能力。
- 不做：以“pi 加插件”或“DeepSeek Harness（DSH）加插件”的形式整合。

## 文件编辑权限

- `.meta/` 默认只读。每次创建、修改、移动或删除其中的内容前，agent 都必须先说明准备修改哪些文件，并取得用户对本次修改的明确确认。一次确认只覆盖本次确认的文件和操作，不代表以后可以自行维护。
- `AGENTS.md` 和 `.meta/TODO.md` 只能在用户明确要求的初始化阶段由 agent 创建或写入。初始化完成后由用户维护，agent 只读；不得补写、勾选、排序、格式化、迁移或删除。
- 初始化 `.meta/` 不等于获准创建或修改 `AGENTS.md` 和 `.meta/TODO.md`；需要写入时，必须在本次初始化要求中明确说明。
- 不得因为执行实验、撰写报告、保存文献笔记或归档，顺带更新 `.meta/` 中的索引、日志或其他未获确认的文件。
