# 快速上手 · 从零运行一个距离查询

[English](README.md) | [简体中文](README_zh.md)

用 CPU 运行本地 Skill `planar-distance`。你将构建一个名为 `distance_query` 的 Node，安装独立的 Gateway，通过 HTTP 验证一次同步查询，再检查节点的续租和退出。实验只做数值计算。

## 1. 准备工作目录

使用 Linux x86_64、CPython 3.11、Bash、curl 和 GNU coreutils。Gateway 使用官方 Ubuntu 20.04 x86_64 构建。选择端口 19853 空闲、可独立运行 Dora 的测试环境。从仓库根目录开始，在同一个 Shell 执行下列命令。

```bash
cd example/planar-distance
python3.11 -m venv .venv
source .venv/bin/activate
python3 -m pip install -r requirements.txt
python3 -m pip check
paos --version
dora --version
export DISTANCE_PYTHON="$PWD/.venv/bin/python3"
mkdir -p inputs
```

[依赖清单](requirements.txt)固定示例的直接依赖。启动器使用虚拟环境内的 Python 路径。Dora 的共享 daemon 负责创建进程，首次启动前先设置 `DISTANCE_PYTHON`。在已有 daemon 的机器上，使用单独测试环境确保新进程取得此变量。

## 2. 下载并校验 Gateway

下载官方 [Gateway v1.1.0](https://github.com/PhyAgentOS/adapter-forge-gateway/releases/tag/v1.1.0)。打包使用仓库自带的 [Core 脚本](../../scripts/package_skill.py)。

```bash
curl -fL --retry 3 -o inputs/gateway.tar.gz \
  https://github.com/PhyAgentOS/adapter-forge-gateway/releases/download/v1.1.0/forge-gateway-v1.1.0-ubuntu20.04-x86_64.tar.gz
echo 'bb42c141b299a854fed2ff31f20be5b83551c7c47a30bce06fccd717da202387  inputs/gateway.tar.gz' | sha256sum -c -
```

## 3. 构建两个归档

```bash
python3 build.py --gateway inputs/gateway.tar.gz --packager ../../scripts/package_skill.py
tar -tvzf dist/distance_query.tar.gz
tar -tzf dist/planar-distance-0.1.0.tar.gz
```

[build.py](build.py)把[启动器](node/distance_query)与[查询实现](node/provider.py)装入目录包，随后在临时副本中同步 Node 摘要，调用官方打包器生成 Skill。`dist/locked-skill.yaml` 记录此次构建使用的清单。每次构建选用新目录，后续构建可加 `--out dist-2`。

## 4. 在本地安装并启动

```bash
paos skill install dist/planar-distance-0.1.0.tar.gz --local --yes
paos forge-node install planar-distance gateway --archive inputs/gateway.tar.gz
paos forge-node install planar-distance planar --archive dist/distance_query.tar.gz
paos forge-node verify planar-distance gateway
paos forge-node verify planar-distance planar
paos skill inspect planar-distance
paos skill start planar-distance --profile cpu
paos skill status planar-distance
```

两个锁名为 `gateway` 和 `planar`。状态输出应显示 `running`，Gateway 和 `geometry.distance` 的 context 均为 `ready`。

## 5. 调用并验证

```bash
python3 verify.py
sleep 17
python3 verify.py
```

[verify.py](verify.py) 每轮先检查工具列表和就绪状态，再对照以下用例。第二轮跨过 15 秒的端点租约，验证持续可用性。手工调用方式见 [Gateway 与工具](../../docs/user_development_guide/skill_ecosystem/06-tools_zh.md)。

| 输入 `(dx_m, dy_m)` | 预期 HTTP 状态 | 返回值或错误 |
| --- | --- | --- |
| `(3, 4)`、`(-3, 4)` | 200 | `distance_m = 5.0` |
| `(0, 0)` | 200 | `distance_m = 0.0` |
| 仅有 `dx_m`、传入布尔值、偏移量为 10001 | 422 | `invalid_argument` |

## 6. 停止运行

```bash
paos skill stop planar-distance
paos skill status planar-distance
```

状态应为 `stopped`，本次 flow 为 `down`。中途退出实验时也执行这组命令。重新打开终端时，先激活虚拟环境并恢复 `DISTANCE_PYTHON`。

## 实测记录

使用 Ubuntu 22.04.5 x86_64 和 Python 3.11.15。依赖清单在新建虚拟环境中验证。仓库示例使用 Core v1.2.0，从空白用户目录启动，在仅开启回环接口的隔离网络中完成复验。节点与 Skill 均从本地归档安装。

| 检查项 | 实测结果 |
| --- | --- |
| `gateway` 与 `planar` | 两个 Node 锁的 SHA-256 校验通过 |
| 首次调用、等待 17 秒后调用、停止并重启后调用 | 三轮工具发现和就绪检查全部通过 |
| 三轮合计 18 次调用 | 9 次数值查询得到预期结果，9 次非法输入返回 HTTP 422 和 `invalid_argument` |
| 停止后状态 | `stopped`，对应 Dora flow 为 `down` |
| 扩展练习 | 同一扩展包中依次启动 `cpu` 和 `cpu-slow`，两者均通过脚本校验 |

这组结果覆盖本地 Skill 生命周期与 Gateway Query。Agent 编排、平台登记和公开安装分别按[验收流程](../../docs/user_development_guide/skill_ecosystem/09-validation_zh.md)验证。

## 下一步练习

沿 [Profile 扩展实验](../../docs/user_development_guide/skill_ecosystem/08-composition_zh.md)新增第二个配置，再读 [任务说明](skill/SKILL.md)、[节点锁](skill/skill.yaml)、[数据流](skill/profiles/cpu/dataflow.yaml)和[路由](skill/profiles/cpu/gateway.yaml)。本例通过本地归档分发，正式发布需走[平台登记流程](../../docs/user_development_guide/skill_ecosystem/10-release_zh.md)。

[返回指南首页](../../docs/user_development_guide/skill_ecosystem/README_zh.md)
