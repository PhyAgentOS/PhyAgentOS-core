# 07 · Skill layout

[English](07-skill.md) | [简体中文](07-skill_zh.md) · [Skill ecosystem guide](README.md)

Maintain workflow instructions, deployment metadata and runtime topology separately. The Agent reads `SKILL.md`, Core validates `skill.yaml` and Dora launches the selected profile's `dataflow.yaml`. The Gateway reads its own mapping of Tool names to Endpoints.

## Directory layout

The contents of the development directory `skill/` become the archive root. The packager generates `archive-manifest.json`.

```text
skill/
├── SKILL.md
├── skill.yaml
├── start.sh                         Optional pre-launch hook
├── assets/                          Optional shared resources
└── profiles/
    └── cpu/
        ├── dataflow.yaml
        └── gateway.yaml
```

Keep the graph and parameters of each profile together. Place small common assets in `assets/`. Manage Node archives, external models, videos, logs and registration records separately.

## Write a v2 manifest

This excerpt covers identity and profile configuration. Use it with the `artifacts` section in the [complete example](../../../example/planar-distance/skill/skill.yaml).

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

| Field | Configuration |
| --- | --- |
| `name` and `version` | Match the registered identity and archive version. Point `skill_document` at the workflow file |
| `gateway_url` | Use the reachable address and port of the Gateway listener |
| `required_tools` | Declare at least one Tool at the top level. A profile inherits the list by default. An explicit, nonempty list replaces it in full. The effective list governs both readiness and the AgentTask allowlist |
| `dataflow` and `required_assets` | Use paths relative to the archive root. Include all referenced static resources |
| `required_binaries` | List executable entry point names. Each must resolve to one Node lock |
| `required_environment` | Names of variables set by the caller before startup. Core checks for values. The Node checks paths, permissions and formats |
| `environment` | Profile-level string pairs, such as `{BP_VARIANT: "MIX"}`. Keep secrets in the deployment environment |
| `startup_timeout_s` | Base the timeout on measured connection, load, registration and data-readiness times |

Core validates manifest fields strictly. Put custom model parameters in separate configuration files and display metadata in the registration form.

### Bind Node artifacts

Each `artifacts.nodes` entry supplies `artifact_id`, `version`, `platform`, `arch`, `artifact_type`, `entrypoint` and `sha256`. Use the exact version and archive digest. The key identifies the Node in `paos forge-node` commands. The runtime uses `entrypoint`. Keep entry point names unique within the Skill.

- `resolver: local` supports local development. Install each locked archive with `--archive`.
- `resolver: registry` resolves missing dependencies through registered artifacts. `paos skill install ... --local` selects the Skill archive source. Node resolution follows the artifact configuration.
- Core checks the Skill's locks before exposing the selected profile's `required_binaries`. Check the availability of all locks in a multi-profile Skill.

### Locate files at runtime

Use `${FORGE_RUNTIME_BIN}/distance_query` as a dataflow `path`. Core also renders `${PAOS_SKILL_ROOT}`, `${PAOS_SKILL_NAME}` and `${PAOS_SKILL_VERSION}`. Refer to a file next to the dataflow with `args: --config gateway.yaml`. Use `${PAOS_SKILL_ROOT}/assets/...` for shared assets.

## Write SKILL.md for the Agent

Describe when to use the Skill, where inputs come from, which Tools to call, how to verify success, and how to recover and release resources. Adapt the [example workflow](../../../example/planar-distance/skill/SKILL.md) and its front matter.

```yaml
---
name: planar-distance
description: Compute the straight-line distance from two planar offsets in the same frame.
metadata: {"PhyAgentOS":{"always":false,"requires":{"runtime":["planar-distance"]}}}
---
```

Use Tool IDs in the instructions. For distance, confirm frame and units, check context first and report `distance_m` with units. For benchmarks, cover catalog selection, Session IDs, shutdown order, result files and metric definitions.

## Prepare weights and external resources

Add a root-level `start.sh` for pre-launch preparation. Core invokes Bash in a child process with the Skill name and version as positional arguments. This read-only example assumes a model profile that declares `MODEL_DIR`.

```bash
#!/usr/bin/env bash
set -eu
profile_dir="$PAOS_SKILL_ROOT/profiles/$PAOS_SKILL_PROFILE"
test -r "$profile_dir/model.yaml"
test -d "${MODEL_DIR:?Set MODEL_DIR before starting the Skill}"
printf 'Preparing %s %s (%s)\n' "$1" "$2" "$PAOS_SKILL_PROFILE"
```

Locate resources using `PAOS_SKILL_ROOT` and `PAOS_SKILL_PROFILE`. `PAOS_HOOK_PYTHON` points to Core's interpreter. Use the declared model environment for specialized libraries. Shell exports remain local to the child process. Supply Node parameters through the profile, Node configuration or an explicit external file.

For downloads, validate cached versions, write to a temporary file and check the digest before switching to the final path. Reuse verified assets on subsequent runs. On preparation failure, identify the missing file or permission and exit with a nonzero status.

See the [Core integration reference](../README.md) and [runtime environment builder](../../../PhyAgentOS/skill_runtime/installer.py). Continue to [dataflow composition](08-composition.md).
