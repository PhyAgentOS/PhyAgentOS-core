# 05 · 节点构建与依赖交付

[English](05-build.md) | [简体中文](05-build_zh.md) · [Skill 生态开发指南](README_zh.md)

节点交付有两个独立选择。第一，程序如何获得依赖。第二，Registry 按哪种归档结构安装。一个目录包可以包含冻结后的运行时，也可以只包含启动器、程序和资源。把依赖来源写进安装说明，使用者才能复现构建者的运行条件。

## 选择构建路线

| 路线 | 仓库实例和构建入口 | 开发者交付 | 宿主准备 |
| --- | --- | --- | --- |
| 原生编译 | [USB Camera](https://github.com/PhyAgentOS/adapter-camera-usb) 和 [Image Viewer](https://github.com/PhyAgentOS/adapter-viewer-image) 的 `cargo build --release --locked` | 二进制、所需动态库说明 | 匹配的系统 ABI、设备或显示后端 |
| Python 冻结 | [Controls](https://github.com/PhyAgentOS/operator-controls) 的 `scripts/build_pyinstaller.sh` | 各入口各自的可执行文件或运行目录 | 系统动态库、设备权限 |
| 模型推理冻结 | [LeRobot](https://github.com/PhyAgentOS/operator-lerobot-runner) 的 `bash scripts/build.sh` | 选定 onefile 或 onedir 产物，保留推理所需模块 | 配套检查点和加速设备 |
| 随包携带环境 | [HumanoidDojo](https://github.com/PhyAgentOS/other-benchmark-humanoiddojo) 的 `python3 scripts/build_node_bundle.py --bundle-env --version 0.1.0` | 启动入口和可迁移环境 | 匹配的驱动、系统库和外部资源 |
| 指定宿主解释器 | [OpenPI](https://github.com/sxshco/operator-openpi-runner) 的 `python scripts/build.py --commit "$(git rev-parse HEAD)"` | 启动器、推理实现、配置约定和依赖清单 | `OPENPI_RUNNER_PYTHON` 指向配套环境，准备权重和运行库 |
| 在宿主同步锁定依赖 | [VLM Action Policy](https://github.com/PhyAgentOS/operator-vlm-action-policy) 的 `bash scripts/build_bundle.sh` | 应用、锁文件和执行 `uv sync --frozen` 的启动器 | 该版本要求的 Python 3.12、uv、依赖源或缓存 |

构建命令在相应仓库根目录运行，先按目标分支的 README 安装构建工具。构建脚本输出的可执行文件还要按平台格式封装。选择分支前核对[运行时版本](11-sources_zh.md)。

## 从项目构建到 Node 交付

| 工程 | 构建检查 | 交付检查 |
| --- | --- | --- |
| Rust 设备节点 | [USB Camera 1.x](https://github.com/PhyAgentOS/adapter-camera-usb/tree/stable/1.x) 使用 `cargo build --release --bins`，在 Linux 上准备 V4L2 开发依赖 | 从 `target/release` 选取实际采集入口，通过设备枚举、首帧和退出测试 |
| Python 驱动 | [Piper 1.x](https://github.com/PhyAgentOS/adapter-robot-piper/tree/stable/1.x) 使用 `uv sync --frozen --extra test` 和 `uv build` | wheel 用于安装到运行环境。将已配置环境封装或选择启动器，再按 Node 格式归档 |
| C++ 驱动 | [Forge 2.x Robot](https://github.com/PhyAgentOS/forge/tree/master/cpp/forge_robot) 使用 CMake，通过 `FORGE_ROBOT_CPP_WITH_DORA=ON` 和 `FORGE_ROBOT_CPP_BUILD_TESTS=ON` 启用 runner 编译链接测试 | 用 `forge_robot_dora_runner_compile` 检查 SDK 链接，再构建具体设备入口并做数据流测试 |
| 多入口仓库 | [Motion 1.x](https://github.com/PhyAgentOS/operator-motion/tree/stable/1.x) 同时维护运动服务与动作策略 | `motion_server` 与 `motion_action_policy` 分别作为节点交付，各有入口和制品锁 |

## 把依赖逐项分配给交付方

1. **应用代码和 Python 库**。冻结方案显式收集动态导入的求解器插件、包元数据和数据文件。宿主方案给出解释器版本、依赖锁、安装命令和入口参数。用真实入口跑到首次模型推理或求解。
2. **本地动态库**。记录 CPU 架构、glibc 基线、CUDA 驱动与计算库、图形后端、设备 SDK。用目标系统验证动态加载，目录包要检查内部共享库。
3. **外部资源**。列出模型 revision、文件摘要、归一化统计、机器人描述和授权条件。大资源放在可配置的外部目录，下载完成后校验，缓存命中时直接复用。
4. **运行时写入**。日志、结果、模型缓存和 JIT 缓存写入用户可写位置。以新的缓存目录测试首次调用，再测第二次启动。随包携带环境时检查解释器路径、软链接和原生扩展的可迁移性。

例如依赖数值优化器的策略，`--help`、模块导入和生成计划都可能只覆盖初始化路径。验收输入应触发至少一次约束求解，并留存有效输出或明确的求解状态。冻结包缺库由构建方补齐。宿主方案按公开清单复验。按清单安装后仍缺库，开发者需修正依赖声明或启动器。目标机缺少已声明的平台条件时，改在匹配环境中复验。

## 两种 Node 归档

```text
executable_tar_gz              directory_tar_gz
archive.tar.gz                 archive.tar.gz
└── distance_native (0755)     └── distance_query/
                                   ├── distance_query (0755)
                                   └── provider.py
```

- 单文件包的根条目为一个普通可执行文件，文件名等于 `entrypoint`。
- 目录包的根条目为一个同名目录，内部同名文件为可执行入口。依赖树内的软链接使用相对路径并解析到该目录内部。硬链接与特殊设备文件需要在构建阶段转换或移出。平台登记的目录包上限为 50,000 个条目。
- 安装后 Core 通过运行目录暴露入口。启动器按自身真实位置寻找代码，配置按显式参数定位，保留调用方工作目录。参见[示例入口](../../../example/planar-distance/node/distance_query)。

## 生成和检查制品

以下命令在 Linux 上执行，工作目录为节点仓库，`dist/distance_native` 为已经编译的单文件产物。用显式文件名控制归档内容。

```bash
set -euo pipefail
chmod 0755 dist/distance_native
mkdir -p artifacts
tar --sort=name --mtime=@0 --owner=0 --group=0 --numeric-owner \
  -C dist -cf - distance_native | gzip -n > artifacts/distance_native.tar.gz
tar -tvzf artifacts/distance_native.tar.gz
sha256sum artifacts/distance_native.tar.gz
wc -c < artifacts/distance_native.tar.gz
```

目录包可直接参考 [build.py](../../../example/planar-distance/build.py) 的 `node_bytes()`。它固定条目顺序、权限和时间，计算最终压缩文件的 SHA-256，并将摘要写入待打包的 Skill 配置。Node 锁使用整个归档的摘要。

检查 Linux ELF 产物时，`file` 查看架构，`readelf -d` 查看动态依赖，`readelf --version-info` 查看目标库需要的符号版本。对打包目录中的原生扩展逐个检查，再在目标系统实际启动。保留源码提交、构建命令、依赖锁、产物摘要和兼容平台。

下一章介绍[工具注册](06-tools_zh.md)。只提供数据端口的节点可直接进入 [Skill 组织](07-skill_zh.md)。
