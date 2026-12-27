# Docker 部署指南

> 版本：1.2.0 · [English](DOCKER.md)

仓库提供用于 `paos` Forge/Skill CLI 的 Docker 镜像，可在容器中安装和查看 Skill、管理 Node，
并运行与主机安装相同的命令。

> 镜像基础：`ghcr.io/astral-sh/uv:python3.12-bookworm-slim`（CPU，约几百 MB）

---

## 镜像包含什么

| 组件 | 说明 |
|:-----|:-----|
| Python 3.12 运行时 | 通过 `uv` 安装 `pyproject.toml` 中的全部依赖 |
| `paos` CLI | 已注册为 entrypoint |
| 配置目录 | `/root/.PhyAgentOS`（通过 volume 持久化到主机） |
| 默认命令 | `paos --help` |

镜像**不包含** Dora CLI、具体 Forge Skill/Node、GPU/CUDA、Isaac Sim、BEHAVIOR-1K 或其他机器人
Runtime 依赖，因此标准镜像不支持 `paos skill start`。托管 Runtime 请在主机原生环境中运行，
参见[用户手册](../zh/02-user-manual.md#托管-skill-profile-所需的-dora-cli)；或构建包含 Dora
CLI v0.4.1、`dora-message` v0.7.0 与所选 Skill 平台依赖的自定义镜像。

---

## 前置条件

- **Docker 20.10+**（daemon 已运行）
- 可选：**Docker Compose v2**（使用 `docker-compose.yml` 时）

```bash
docker --version
docker info   # 确认 daemon 已启动
```

---

## 构建与运行

以下 `./scripts/install.sh` 命令在仓库根目录执行。

```bash
# 构建镜像
./scripts/install.sh

# 运行任意 Forge/Skill 命令
./scripts/install.sh skill list
./scripts/install.sh skill search <skill-name>
./scripts/install.sh forge-node verify <skill-name> <node-id>
```

### 完整命令列表

| 命令 | 用途 |
|:-----|:-----|
| `./scripts/install.sh` | （默认）构建镜像 |
| `./scripts/install.sh build` | 仅构建镜像 |
| `./scripts/install.sh skill <args...>` | 运行 `paos skill` 命令 |
| `./scripts/install.sh forge-node <args...>` | 运行 `paos forge-node` 命令 |
| `./scripts/install.sh shell` | 打开镜像内 shell |
| `./scripts/install.sh help` | 显示帮助 |

---

## 配置与环境变量

### 数据目录

配置、已安装 Skill、Runtime 状态与生命周期日志位于主机 `~/.PhyAgentOS`，通过 volume 挂载到
容器：

```
主机 ~/.PhyAgentOS  ⟷  容器 /root/.PhyAgentOS
```

删除镜像不会丢失数据。

### 可配置环境变量

| 变量 | 默认值 | 说明 |
|:-----|:-------|:-----|
| `PAOS_DATA_DIR` | `~/.PhyAgentOS` | 配置与数据目录 |
| `PAOS_IMAGE` | `phyagentos:latest` | 镜像标签 |
| `PAOS_RESOURCE_REGISTRY_URL` | 未设置 | 覆盖容器内的 `resourceRegistry.url` |

示例：

```bash
PAOS_DATA_DIR=/data/paos ./scripts/install.sh skill list
```

### Registry 配置

在 `~/.PhyAgentOS/config.json` 中设置 `resourceRegistry.url`，或向容器传入
`PAOS_RESOURCE_REGISTRY_URL`。参见
[Forge 配置参考](https://github.com/PhyAgentOS/PhyAgentOS-core/blob/main/docs/zh/04-forge-configuration-reference.md)。

---

## 使用 Docker Compose

```bash
# 查看 CLI 帮助
docker compose run --rm phyagentos

# 运行 Skill 命令
docker compose run --rm phyagentos skill list
```

---

## 直接使用 Docker

`docker build` 必须在仓库根目录执行：

```bash
docker build -t phyagentos:latest .

docker run --rm -v ~/.PhyAgentOS:/root/.PhyAgentOS phyagentos:latest --help
docker run --rm -v ~/.PhyAgentOS:/root/.PhyAgentOS phyagentos:latest skill list
```

---

## 已知限制

### 1. 不包含托管 Forge Skill Runtime

标准镜像没有 Dora CLI 或具体 Forge Runtime 制品。`paos skill start` 需要显式扩展镜像，加入
Dora CLI v0.4.1、`dora-message` v0.7.0 与所选 Skill 的平台依赖。

### 2. 容器以 root 运行

为与 `~/.PhyAgentOS:/root/.PhyAgentOS` 挂载约定保持一致，镜像默认以 root 运行。生产环境可
增加非 root 用户与 healthcheck。

### 3. 不含 GPU 支持

这是 CPU 镜像，不支持 Isaac Sim / BEHAVIOR-1K 或其他 CUDA 仿真。需要 GPU 时请切换为
`nvidia/cuda` 基础镜像并使用 `--gpus all`。

---

## 排错

| 现象 | 解决 |
|:-----|:-----|
| `docker: command not found` | 安装 Docker：<https://docs.docker.com/get-docker> |
| `Cannot connect to the Docker daemon` | 启动 Docker Desktop 或 `sudo systemctl start docker` |
| 构建 OOM / 缓慢 | 增加 Docker 内存；首次构建下载依赖，后续使用缓存 |
| Skill 无法访问 Registry | 设置 `PAOS_RESOURCE_REGISTRY_URL` 或 `resourceRegistry.url` |
| `paos skill start` 报缺少 Dora | 使用主机原生安装，或为镜像加入 Dora CLI |

---

## 相关文件

- [`Dockerfile`](../../Dockerfile) — 镜像构建定义
- [`docker-compose.yml`](../../docker-compose.yml) — Compose 编排
- [`.dockerignore`](../../.dockerignore) — 构建忽略规则
- [`scripts/install.sh`](../../scripts/install.sh) — 容器辅助脚本
