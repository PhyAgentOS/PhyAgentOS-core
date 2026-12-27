# PhyAgentOS Core Developer Manual

[中文](../zh/03-developer-manual.md) · [Documentation index](../README.md)

> Documentation version: 1.2.0.

This manual covers Core implementation: the Forge Tool API client, Skill and Node installation,
Runtime management, configuration, and tests. For robot, Node, and Skill development, start with
the [TrackB framework guide](../user_development_guide/track_b/README.md). The
[Forge Tool API contract](../forge/README.md) is the canonical reference for routes, identities,
and lifecycle semantics.

## 1. Development invariants

1. Robot execution has one physical path: `ForgeToolClient → Gateway Tool API → ToolEndpoint`.
2. PAOS owns Skill installation, Runtime lifecycle, and the Tool API client; it never executes the
   robot itself.
3. `tool_id`, `endpoint_id`, `invocation_id`, and `attempt_id` remain distinct. A host may add task
   or revision identifiers, but it must not alias them to Gateway identities.
4. Forge ToolResult and invocation events are authoritative execution facts.
5. Action/Session admission, cancel/stop acceptance, timeout, and `unknown` do not prove physical
   stop.
6. Runtime artifacts are installed only after bounded archive and digest verification.
7. An embedded agent loop, model providers, chat channels, and a message gateway are out of scope.

## 2. Module map

| Module | Responsibility |
|:-------|:---------------|
| `cli/commands/` | `paos agent`, `paos skill`, and `paos forge-node` command implementations |
| `forge/tool_client.py` | Strict asynchronous HTTP client and response validation |
| `config/` | Configuration schema, loading, and instance data paths |
| `skill_runtime/manifest.py` | Manifest-v2 validation |
| `skill_runtime/archive.py` | Safe archive extraction and file-inventory verification |
| `skill_runtime/installer.py` | Transactional Skill/Node installation, removal, and environment building |
| `skill_runtime/registry.py` | Registry client, static index, download cache |
| `skill_runtime/manager.py` | Dora Runtime start, status, stop, and logs |
| `skill_runtime/state.py` | Per-Skill runtime state and atomic replacement |
| `skill_runtime/integration.py` | Active Runtime discovery and Tool client bridge |
| `utils/` | Shared helpers |

## 3. Forge Tool API client

`ForgeToolClient` accepts only JSON object envelopes with `ok=true` and object-valued `data`.
Errors preserve HTTP status, error code, retryability, and any returned invocation identity.

```python
from PhyAgentOS.forge.tool_client import ForgeToolClient

async with ForgeToolClient(gateway_url) as client:
    context = await client.get_tool_context("sim.move_eef")
    result = await client.invoke_query(
        "mujoco-piper",
        "sim.get_robot_info",
        arguments={},
        caller_id="paos:diagnostic:example",
    )
```

Routes, response codes, and pending/cancel/stop semantics are defined in the
[Forge Tool API contract](../forge/README.md#2-tool-discovery-and-context). Keep the client
implementation aligned with that contract rather than introducing a second route definition here.

Path components are percent-encoded. Admission must contain a non-empty `invocation_id`; Action
also requires `attempt_id`. A timeout leaves an unknown record, and recovery never repeats the POST.

## 4. Tool context and invocation

Diagnostic Query and task-bound calls use the same HTTP methods. A host must read Tool context
before invoking, validate its arguments against the declared schema, and preserve returned
invocation identities. Tool wrappers must never invent a Gateway identity or result.

The public tool catalog and semantics are maintained in the
[API contract](../forge/README.md#6-agent-tools). Host-side task aggregation, evidence policy, and
semantic verification belong to the host, not this core.

## 5. Skill and Node installation

Manifest fields, Node archive layouts, and startup-hook environment are documented in the
[Bundle and Tool integration reference](../user_development_guide/README.md#4-build-a-manifest-v2-skill-bundle).
Core implements these contracts in `skill_runtime/manifest.py`, archive validators, and installers.

Archive validation rejects absolute or traversing paths, links outside the supported node-tree
cases, duplicate or colliding paths, oversized files, expansion-limit violations, missing
inventory entries, and digest mismatches. Skill and Node installers stage content, validate it,
then atomically replace the target with rollback support.

A verified Skill lock supplies a Node digest when the Registry omits its duplicate digest field.
The Node download size is resolved from Registry metadata or the direct-download endpoint before
entering the cache. Any Registry digest that is present must match the lock.

## 6. Runtime management

RuntimeManager:

1. resolves the installed Skill and profile;
2. materializes the locked environment without mutating installed nodes; its digest covers the
   exact dataflow path and the SHA-256 of every regular file beside that dataflow;
3. checks the Dora CLI, dataflow, required files, and environment;
4. refuses to adopt an unmanaged Gateway already using the address;
5. persists `starting` and runs the optional Bundle start hook as
   `bash <bundle>/start.sh <name> <version>` with inherited stdio;
6. checks the local Dora services, runs `dora up` when needed, and starts the named flow;
7. waits for the flow, `GET /tools`, and all required Tool contexts;
8. persists running/failed/stopped state and lifecycle logs.

Dataflow rendering resolves `FORGE_RUNTIME_BIN`, `PAOS_SKILL_ROOT`, `PAOS_SKILL_NAME`, and
`PAOS_SKILL_VERSION`; the two Skill identity values are also supplied to Dora process
environments. Start, stop, Skill install/update commit, and removal share a non-blocking per-Skill
cross-process lock. Status preserves `starting` while that lock proves startup is still active,
while a stale unlocked `starting` state is reconciled normally.

The current Forge Skill compatibility baseline is Dora CLI v0.4.1 with `dora-message` v0.7.0.
RuntimeManager requires compatible command behavior but does not enforce an exact semantic version;
operators must prevent a mismatched coordinator/daemon from being reused. Dora is a host runtime
prerequisite, not a Python dependency and not part of a Skill Bundle.

A normal stop is rejected while non-terminal invocations, Sessions, or task bindings remain
tracked. Force stop records an audit event and does not change invocation truth.

## 7. Registry and availability

Artifacts require an expected size and SHA-256 before entering the cache. Static indexes provide
both values directly. Resumed downloads are verified again before installation. An empty Registry
URL permits only local bundles or an explicit static index. `PAOS_RESOURCE_REGISTRY_URL` overrides
`resourceRegistry.url`.

`discover_active_runtime` reconciles persisted state, Dora flow, Gateway health, and required Tool
contexts. At most one Runtime may be active; the active manifest is the only Gateway URL source.
The public Registry lookup is name-based. A requested CLI version is validated against the
downloaded Skill manifest before Node resolution rather than appended to the Registry URL.

## 8. Extension workflows

For robot/model configuration, new profiles, or new Nodes, follow the
[three TrackB extension modes](../user_development_guide/track_b/SKILL_DEVELOPMENT.md) and
[Piper X example](../user_development_guide/PIPER_X_DEMO.md).

Core changes should extend the existing generic client or installer only when the capability
requires it. Preserve the API contract and add focused regression coverage at the affected
implementation boundary. Do not add an alternate execution path to Dora.

## 9. Test gates

```bash
ruff check PhyAgentOS tests
python -m compileall -q PhyAgentOS tests
pytest -q
```

Tests should cover response contracts, Session ownership, pending/cancel/stop/timeout/unknown
semantics, archive attacks, transactional rollback, Registry verification, and Runtime
health/stop. Concrete hardware/simulator tests are conditional on independently installed
matching artifacts and Dora availability.

## Next reading

- [Forge Tool API Integration Contract](../forge/README.md)
- [Bundle and Tool Integration Reference](../user_development_guide/README.md)

## Node development references

- [TrackB framework guide](../user_development_guide/track_b/README.md)
- [Piper X MuJoCo development example](../user_development_guide/PIPER_X_DEMO.md)
