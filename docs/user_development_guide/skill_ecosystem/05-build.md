# 05 · Building Nodes and delivering dependencies

[English](05-build.md) | [简体中文](05-build_zh.md) · [Skill ecosystem guide](README.md)

Decide how the program obtains its dependencies and which archive layout the Registry installs. A directory archive can contain a frozen runtime or a launcher, application code and resources. Specify the source of each dependency so a user can reproduce the build environment's runtime conditions.

## Choose a build strategy

| Strategy | Source and build command | Developer supplies | Host supplies |
| --- | --- | --- | --- |
| Native binary | [USB Camera](https://github.com/PhyAgentOS/adapter-camera-usb) and [Image Viewer](https://github.com/PhyAgentOS/adapter-viewer-image) use `cargo build --release --locked` | Binary and list of shared libraries | Matching ABI, device or display backend |
| Frozen Python | [Controls](https://github.com/PhyAgentOS/operator-controls) runs `scripts/build_pyinstaller.sh` | Executable or runtime directory for each entry point | System libraries and device permissions |
| Frozen inference | [LeRobot](https://github.com/PhyAgentOS/operator-lerobot-runner) uses `bash scripts/build.sh` | onefile or onedir output with inference modules | Matching checkpoints and accelerator |
| Bundled environment | [HumanoidDojo](https://github.com/PhyAgentOS/other-benchmark-humanoiddojo) uses `python3 scripts/build_node_bundle.py --bundle-env --version 0.1.0` | Launcher and relocatable environment | Compatible drivers, system libraries and external assets |
| Host interpreter | [OpenPI](https://github.com/sxshco/operator-openpi-runner) uses `python scripts/build.py --commit "$(git rev-parse HEAD)"` | Launcher, inference code, configuration contract and requirements | Set `OPENPI_RUNNER_PYTHON` to the matching environment and prepare weights and libraries |
| Sync locked dependencies on the host | [VLM Action Policy](https://github.com/PhyAgentOS/operator-vlm-action-policy) uses `bash scripts/build_bundle.sh` | Application, lockfile and launcher running `uv sync --frozen` | Python 3.12, uv and access to packages or a cache for this version |

Select [compatible branches](11-sources.md) first. Install the build tools listed in each branch's README and run the commands from that repository's root. Package the resulting executable using the required archive layout.

## Turn project outputs into Nodes

| Project | Build check | Distribution check |
| --- | --- | --- |
| Rust device | [USB Camera 1.x](https://github.com/PhyAgentOS/adapter-camera-usb/tree/stable/1.x) uses `cargo build --release --bins` with Linux V4L2 development headers | Select the capture executable from `target/release` and check enumeration, first frame and exit |
| Python driver | [Piper 1.x](https://github.com/PhyAgentOS/adapter-robot-piper/tree/stable/1.x) uses `uv sync --frozen --extra test` and `uv build` | Install the wheel into the runtime environment. Bundle that environment or supply a launcher before archiving |
| C++ driver | [Forge 2.x Robot](https://github.com/PhyAgentOS/forge/tree/master/cpp/forge_robot) uses CMake with `FORGE_ROBOT_CPP_WITH_DORA=ON` and `FORGE_ROBOT_CPP_BUILD_TESTS=ON` | Check SDK linkage with `forge_robot_dora_runner_compile`, then build the device executable and test the graph |
| Multiple entry points | [Motion 1.x](https://github.com/PhyAgentOS/operator-motion/tree/stable/1.x) maintains the motion service and action policy together | Distribute `motion_server` and `motion_action_policy` as separate Nodes with individual entry points and locks |

## Assign responsibility for dependencies

1. **Application and Python packages.** Frozen builds need dynamically imported solver plugins, package metadata and data files. A host environment needs an interpreter version, dependency lock, installation steps and launcher arguments. Exercise the first real inference or solve through the packaged entry point.
2. **Native libraries.** Record architecture, glibc baseline, CUDA driver and compute libraries, graphics backend and device SDK. Test dynamic loading on the target, including shared libraries inside a directory archive.
3. **External assets.** List model revision, file digests, normalization statistics, robot description and licenses. Store large resources in configurable external directories. Verify downloaded files before reuse.
4. **Writable state.** Put logs, results, model caches and JIT caches in user-writable locations. Test with a fresh cache and again after restart. For bundled environments, check interpreter paths, symlinks and native extension portability.

For a policy that relies on an optimizer, help text, imports and planning may only exercise initialization. Trigger a real constraint solve and retain the output or solver status. The packager supplies missing frozen dependencies. For a host installation, follow the published requirements. A missing library after all documented steps calls for a corrected dependency list or launcher. A missing declared system prerequisite calls for a compatible test environment.

## Node archive layouts

```text
executable_tar_gz              directory_tar_gz
archive.tar.gz                 archive.tar.gz
└── distance_native (0755)     └── distance_query/
                                   ├── distance_query (0755)
                                   └── provider.py
```

- A single-file archive contains one regular executable at its root with the name in `entrypoint`.
- A directory archive has one top-level directory of the same name, containing the matching executable and runtime tree. Relative symlinks must resolve inside that directory. Remove or convert hard links and special files before packaging. The registration limit for this directory format is 50,000 entries.
- Core exposes the entry point in a runtime directory. Resolve code relative to the real launcher path, pass configuration explicitly and preserve the working directory. See the [example launcher](../../../example/planar-distance/node/distance_query).

## Create and inspect an artifact

Run these commands at the Node repository root on Linux. The compiled executable is `dist/distance_native`. Naming the entry explicitly keeps the archive contents predictable.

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

For directory archives see `node_bytes()` in [build.py](../../../example/planar-distance/build.py). It fixes entry order, permissions and timestamps, hashes the final compressed archive and writes that SHA-256 into the staged Skill lock.

For Linux ELF artifacts, use `file` for architecture, `readelf -d` for linked dependencies and `readelf --version-info` for required symbol versions. Inspect every native extension and launch the result on the target OS. Preserve the source commit, build command, dependency lock, digest and supported platforms.

Continue with [Tool registration](06-tools.md). Data-only Nodes can go straight to [Skill layout](07-skill.md).
