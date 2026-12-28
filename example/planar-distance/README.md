# Quickstart · Run a planar distance Query

[English](README.md) | [简体中文](README_zh.md)

Run the `planar-distance` Skill on a CPU. Build the `distance_query` Node, install a separate Gateway, exercise a synchronous Query over HTTP and check lease renewal and shutdown. This example only computes numeric results.

## 1. Prepare a workspace

Use Linux x86_64 with CPython 3.11, Bash, curl and GNU coreutils. The Gateway release targets Ubuntu 20.04 x86_64. Choose an isolated environment with port 19853 free and its own Dora services. Start at the repository root and use one shell for the commands below.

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

The [requirements file](requirements.txt) pins direct dependencies. The launcher uses the virtual environment's Python executable. Dora's shared daemon spawns the processes, so set `DISTANCE_PYTHON` before starting it. On hosts with an existing daemon, use a separate test environment so the Node inherits this variable.

## 2. Download and verify the Gateway

Get the official [Gateway v1.1.0](https://github.com/PhyAgentOS/adapter-forge-gateway/releases/tag/v1.1.0). The build uses the [Core packager](../../scripts/package_skill.py) from this checkout.

```bash
curl -fL --retry 3 -o inputs/gateway.tar.gz \
  https://github.com/PhyAgentOS/adapter-forge-gateway/releases/download/v1.1.0/forge-gateway-v1.1.0-ubuntu20.04-x86_64.tar.gz
echo 'bb42c141b299a854fed2ff31f20be5b83551c7c47a30bce06fccd717da202387  inputs/gateway.tar.gz' | sha256sum -c -
```

## 3. Build both archives

```bash
python3 build.py --gateway inputs/gateway.tar.gz --packager ../../scripts/package_skill.py
tar -tvzf dist/distance_query.tar.gz
tar -tzf dist/planar-distance-0.1.0.tar.gz
```

[build.py](build.py) places the [launcher](node/distance_query) and [provider](node/provider.py) into a directory archive, updates the Node digest in a temporary copy of the manifest and runs the official Skill packager. See `dist/locked-skill.yaml` for the exact manifest. Choose a fresh output directory for each build, for example `--out dist-2`.

## 4. Install and start locally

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

The lock keys are `gateway` and `planar`. Look for `running` and confirm that the Gateway and the `geometry.distance` context are both `ready`.

## 5. Call the Tool and verify its results

```bash
python3 verify.py
sleep 17
python3 verify.py
```

[verify.py](verify.py) checks discovery and readiness on every run, then exercises these cases. The second run crosses the 15-second lease interval. For manual requests see [Gateway and Tools](../../docs/user_development_guide/skill_ecosystem/06-tools.md).

| Input `(dx_m, dy_m)` | HTTP status | Output or error |
| --- | --- | --- |
| `(3, 4)` and `(-3, 4)` | 200 | `distance_m = 5.0` |
| `(0, 0)` | 200 | `distance_m = 0.0` |
| Missing `dy_m`, a Boolean value or an offset of 10001 | 422 | `invalid_argument` |

## 6. Shut down

```bash
paos skill stop planar-distance
paos skill status planar-distance
```

Expect `stopped` and a `down` flow. Use these commands after an interrupted exercise as well. In a new shell, activate the environment and set `DISTANCE_PYTHON` again.

## Validation record

The test used Ubuntu 22.04.5 x86_64 and CPython 3.11.15. The dependency list was tested in a fresh virtual environment. The repository example was then run with Core v1.2.0 and an empty home directory. The test used local Node and Skill archives in a network namespace with only loopback enabled.

| Check | Observed result |
| --- | --- |
| `gateway` and `planar` | Both Node locks passed SHA-256 verification |
| Initial call, call after 17 seconds, call after stop and restart | Discovery and readiness passed on all three runs |
| 18 calls across three runs | 9 expected numeric results and 9 HTTP 422 responses with `invalid_argument` |
| Shutdown | `stopped` with the corresponding Dora flow `down` |
| Profile exercise | `cpu` and `cpu-slow` passed sequentially in the extended Bundle |

This record covers local lifecycle operations and Gateway Query calls. [Validation](../../docs/user_development_guide/skill_ecosystem/09-validation.md) describes separate checks for Agent orchestration, platform registration and public installation.

## Next steps

Add a second configuration using the [profile exercise](../../docs/user_development_guide/skill_ecosystem/08-composition.md). Trace the [workflow](skill/SKILL.md), [Node locks](skill/skill.yaml), [dataflow](skill/profiles/cpu/dataflow.yaml) and [routing](skill/profiles/cpu/gateway.yaml). The example uses local archives. See [registration and release](../../docs/user_development_guide/skill_ecosystem/10-release.md) for distribution.

[Back to the guide](../../docs/user_development_guide/skill_ecosystem/README.md)
