# PhyAgentOS Operations Manual

[English](README.md) | [简体中文](README_zh.md)

> Version: 1.2.0

This is the operations reference for Skill installation, Runtime startup, reconciliation, stop,
recovery, and backups. Development starts with the [contribution guide](../../CONTRIBUTING.md).

## 1. Runtime model

```text
Agent host → Forge Tool API client → Gateway /tools
                                      │
                                      ▼
                            ToolInvocation → ToolEndpoint → Dora → robot/simulator
```

Gateway owns execution. PAOS owns Skill installation and the explicit lifecycle of installed
Bundle profiles. The active Skill manifest is the only source of the Gateway URL.

## 2. Pre-deployment checks

### PAOS host

- Python 3.11 or 3.12 and the intended environment are installed.
- `paos skill list` reads the expected data directory and configuration.
- PAOS data paths and lifecycle logs have sufficient permissions and disk space.

### Skill Runtime

- Skill Bundle metadata includes size and SHA-256; every Node lock has an exact SHA-256 and resolves
  to a sized direct download.
- Required binaries are executable, required assets exist, and required environment variables are set.
- Dora CLI v0.4.1 with `dora-message` v0.7.0, the current Forge Skill compatibility baseline, is
  installed and on `PATH`; `dora --version` reports both expected versions. Installation is
  documented in the [user manual](../en/02-user-manual.md#dora-cli-for-managed-skill-profiles).
- The profile Gateway address is not occupied by an unmanaged process.

### Forge Gateway

- `GET /tools` returns a successful object envelope.
- Required ToolSpecs and `/tools/{tool_id}/context` are present and ready.
- Endpoint operation `max_concurrency` matches the robot's safe concurrency.
- ToolSpec semantics, schemas, bindings, and readiness match the installed Skill manifest.

### Persistence

- Skill bundles, Runtime state, Registry cache, and lifecycle logs are on durable storage.
- Host-owned task and artifact data follow the host's own backup policy.

## 3. Startup and health

For a managed Skill profile:

```bash
paos skill inspect <skill-name>
paos skill start <skill-name> --profile <profile>
paos skill status <skill-name>
```

`paos skill start` runs `dora check` and invokes `dora up` if the local coordinator and daemon are
not ready; operators do not need to start them separately. After startup, `dora check` should
succeed.

Healthy Runtime status requires persisted `running`, a live named Dora flow, Gateway `/tools`, and
ready context for every Tool resolved from the selected profile's `required_tools` override, or the
manifest-wide `required_tools` when the profile omits it. Use `paos skill logs <name>` for
lifecycle and Dora launch logs. Stop the active Runtime before starting a different profile.

The host uses only the Gateway identity and URL of this managed active Runtime.

## 4. Task monitoring

Host-managed task identities are separate from Gateway identities:

| Identity | Owner | Use |
|:---------|:------|:----|
| `tool_id` / `endpoint_id` | Gateway | Tool and implementation endpoint |
| `invocation_id` | Gateway | One asynchronous Action or Session lifecycle |
| `attempt_id` | Gateway | One execution attempt |
| host task/revision IDs | Host | Host-side aggregation and verification |

Use the task-bound Action or Session status/result routes for execution truth. A result endpoint may
return HTTP 202 while pending.

## 5. Cancellation and stop

For one Action, request cancellation, then continue status/result reconciliation. For all host-owned
Actions, request cancellation through the host and reconcile each invocation. Stop task-owned
Sessions through the Session stop route; shared and runtime-owned Sessions retain their independent
lifecycle.

Never report `requested`, `accepted`, a timeout, or `unknown` as proof of physical stop. Do not
retry the motion until effect reconciliation is complete.

Stop a managed Runtime only after tracked invocations and Sessions are terminal:

```bash
paos skill stop <skill-name>
```

`--force` is reserved for an operator who has independently assessed the physical system. Before
stopping the managed Dora flow it makes best-effort cancel/stop requests for tracked Actions and
Sessions, then records each request and unresolved reference in the Runtime audit. Acceptance does
not prove termination and Gateway invocation results are not rewritten.

## 6. Graceful shutdown

1. Stop admitting new host tasks.
2. Reconcile every Action/Session invocation.
3. Finalize or cancel the host task.
4. Stop the Skill Runtime profile.
5. Stop shared infrastructure only if no other profile uses it.

## 7. Crash restart

After a PAOS restart, query every persisted `invocation_id` and update the host record from Gateway
status/result. Do not recreate or resubmit an Action or Session from local intent. If Gateway can no
longer resolve an invocation, treat the effect as unknown and escalate to physical-state
inspection.

`paos skill status <name>` reconciles Runtime state against Dora and Gateway health. It can move a
persisted starting/running state to failed when the flow or Tool contexts are unavailable; restart
only after diagnosing the previous flow.

## 8. Backup and disk management

With PAOS stopped, back up the Runtime and Skill trees:

```text
~/.PhyAgentOS/skills/
~/.PhyAgentOS/run/skills/
~/.PhyAgentOS/logs/skills/
~/.PhyAgentOS/forge_runtime/
~/.PhyAgentOS/config.json
```

Also retain installed Bundle/Node manifests and any host-owned task records and artifacts according
to the deployment's policy.

## 9. Failure layers

| Layer | Typical symptom | First action |
|:------|:----------------|:-------------|
| Registry/install | Digest, size, manifest, or lock failure | Correct the signed metadata or artifact; do not bypass validation. |
| Runtime | Dora flow or Gateway health unavailable | Inspect `paos skill status` and `paos skill logs`. |
| Tool context | Tool missing, unbound, or not ready | Inspect ToolSpec, Endpoint, frame, and required profile. |
| Admission | HTTP/contract failure | Preserve any returned invocation ID; determine whether Gateway accepted work. |
| Execution | pending, failed, cancelled, or unknown | Reconcile using the same invocation ID and inspect physical state when uncertain. |

## 10. Operational acceptance checklist

- [ ] Package and runtime version report 1.2.0.
- [ ] Required Skill Bundle and all node artifacts verify.
- [ ] Managed Runtime reaches ready and all Tool contexts are healthy.
- [ ] Diagnostic Query and Action/Session calls use the same Gateway Tool API.
- [ ] Action/Session admission, pending, terminal, cancel/stop, timeout, ownership, and unknown behavior are exercised.
- [ ] Backups include Skill, Runtime state, and lifecycle logs.
- [ ] Concrete Skill/hardware acceptance is recorded separately with exact assets, nodes, and environment.

## Next reading

- [User Manual](../en/02-user-manual.md)
- [Forge Tool API Contract](../forge/README.md)
