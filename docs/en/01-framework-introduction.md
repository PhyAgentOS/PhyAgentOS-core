# PhyAgentOS Framework Introduction

[中文](../zh/01-framework-introduction.md) · [Documentation index](../README.md)

> Documentation version: 1.2.0.

## 1. Positioning

PhyAgentOS is the Forge core for embodied tasks. It installs and runs versioned Forge Skills,
verifies locked Node artifacts, manages Dora profiles, and exposes the Forge Gateway Tool API to an
independent agent host.

Cognitive planning, model access, task ledgers, and user conversations belong to the host. The built-in PAOS Agent
plugin is the reference host; any host that can call the documented Tool API can use the same
Skills. This repository does not run an agent loop or message channels.

## 2. Execution boundary

```text
Agent host (goal, model, task ledger)
        │  Query / Action / Session
        ▼
Forge Tool API client (this package) ──► Gateway /tools
                                              │
                                              ▼
                                  ToolInvocation → ToolEndpoint
                                              │
                                              ▼
                                    Dora → robot / simulator
```

Gateway owns admission and execution. PAOS owns Skill installation, Runtime lifecycle, and the
Tool API client. A host decides how it records a user task and whether a result is semantically
successful.

Bound Action and Session calls return an `invocation_id` and `attempt_id`. Admission is not
completion; cancellation acceptance, a local timeout, or an `unknown` outcome does not prove that a
physical action stopped and cannot justify a blind retry.

## 3. Identities

| Identity | Owner | Meaning |
|:---------|:------|:--------|
| `tool_id` | Gateway | Stable Tool identity declared by a ToolSpec. |
| `endpoint_id` | Gateway | Implementation endpoint selected for an invocation. |
| `invocation_id` | Gateway | One asynchronous Action or Session lifecycle. |
| `attempt_id` | Gateway | One execution attempt. |
| `skill` / `version` | PAOS | Installed manifest-v2 Bundle identity. |
| `profile` | PAOS | Named Dora runtime configuration selected for a Skill. |

A host may add its own task or revision identifiers, but it must not treat them as aliases for
Gateway invocation identities.

## 4. Query, Action, and Session

- `query` is synchronous and returns data directly. It may be used as a diagnostic read.
- `action` is asynchronous: admission returns an invocation, and the caller reconciles status and
  result.
- `session` is an owned asynchronous resource. Status and result use the common invocation routes;
  stopping uses the Session stop route.

The selected endpoint operation enforces `max_concurrency`; PAOS does not add a cross-Tool lease.
The ToolSpec is the source of input/output schema, readiness, and robot frame information.

## 5. Skill Runtime

Skill Runtime installs and manages manifest-v2 Bundles. Installation requires safe contained
paths, bounded extraction, a SHA-256 file inventory, strict manifest validation, staging, atomic
replacement, and rollback.

Each Node lock fixes artifact ID, version, platform, architecture, archive type, entrypoint, and
SHA-256. `executable_tar_gz` archives contain one root-level executable; `directory_tar_gz`
archives contain one root directory named after the entrypoint holding the executable and its
runtime tree.

A managed Runtime requires Dora CLI v0.4.1 with `dora-message` v0.7.0 as the current Forge Skill
compatibility baseline. Startup runs an optional `start.sh`, starts local Dora services when
needed, launches the named profile, and waits for Gateway `/tools` and every required Tool context.
A healthy active Runtime makes its manifest the only source of the Gateway URL.

## 6. Registry and distribution

Skill and Node downloads use the anonymous Resource Registry at `resourceRegistry.url`,
`PAOS_RESOURCE_REGISTRY_URL`, or an explicit schema-v3 static index. Downloads happen only after an
explicit CLI command. Installation verifies the archive size and SHA-256, every locked Node digest,
and the manifest before committing.

Concrete Forge Skills, Nodes, models, and simulation assets are not part of this source tree or the
Python distribution. They are obtained separately for local testing or deployment.

## 7. Persistence

```text
~/.PhyAgentOS/
├── config.json
├── skills/<skill>/            installed manifest-v2 Bundles
├── cache/                     content-addressed Registry downloads
├── forge_runtime/             independently installed Node artifacts
├── run/skills/<skill>.json    per-Skill runtime state
└── logs/skills/               runtime lifecycle logs
```

Runtime state and lifecycle logs stay under the PAOS data directory.

## 8. Code map

| Area | Path |
|:-----|:-----|
| CLI (`paos skill`, `paos forge-node`) | `PhyAgentOS/cli/commands/` |
| Forge Tool API client | `PhyAgentOS/forge/tool_client.py` |
| Skill Runtime | `PhyAgentOS/skill_runtime/` |
| Configuration | `PhyAgentOS/config/` |
| Shared helpers | `PhyAgentOS/utils/` |

## 9. Implemented scope

This core supports Tool discovery/context, Query, Action, and Session transport through the Tool
API; verified Skill installation and removal; locked Node installation and verification; managed
Dora Runtime start, status, switch, reconciliation, and stop. Cross-Tool resource leases, implicit
Registry downloads, bundled robot assets, and an embedded agent loop are outside the implemented
scope.

## Next reading

- [User Manual](02-user-manual.md)
- [Core Developer Manual](03-developer-manual.md)
- [Forge Configuration Reference](04-forge-configuration-reference.md)
- [Forge Tool API Integration Contract](../forge/README.md)
