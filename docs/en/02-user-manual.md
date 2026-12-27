# PhyAgentOS User Manual

[中文](../zh/02-user-manual.md) · [Documentation index](../README.md)

> Documentation version: 1.2.0.

## 1. Install and initialize

PhyAgentOS supports Python 3.11 and 3.12. Forge Gateway, Dora, robot drivers, simulator assets,
and locked Node artifacts are deployed separately when a robot Skill needs them.

```bash
git clone https://github.com/PhyAgentOS/PhyAgentOS-core.git
cd PhyAgentOS-core
python -m pip install -e .
```

For development:

```bash
python -m pip install -e ".[dev]"
pytest
ruff check PhyAgentOS tests
```

The default configuration is `~/.PhyAgentOS/config.json`, which currently contains only
`resourceRegistry.url`. The CLI reads configuration on demand and uses built-in defaults when the
file is absent.

### Dora CLI for managed Skill profiles

Dora is not needed to search for a Skill or complete `paos skill install`. It is a host
prerequisite for `paos skill start`, because RuntimeManager uses the `dora` command to manage the
selected profile. PhyAgentOS 1.2.0 uses Dora CLI v0.4.1 and `dora-message` v0.7.0 as its Forge
Skill compatibility baseline; pin this exact release for reproducible deployments.

Linux or macOS, using the versioned official installer:

```bash
curl --proto '=https' --tlsv1.2 -LsSf \
  https://github.com/dora-rs/dora/releases/download/v0.4.1/dora-cli-installer.sh | sh
```

Windows PowerShell:

```powershell
powershell -ExecutionPolicy ByPass -c "irm https://github.com/dora-rs/dora/releases/download/v0.4.1/dora-cli-installer.ps1 | iex"
```

With an existing Rust toolchain:

```bash
cargo install dora-cli --version 0.4.1 --locked
```

Open a new shell if the installer changed `PATH`, then verify the executable:

```bash
dora --version
# dora-cli 0.4.1
# dora-message: 0.7.0
```

RuntimeManager verifies the command interface but does not enforce the semantic version or upgrade
Dora automatically. Keep the CLI, coordinator, daemon, and locked Skill Nodes on the compatible
protocol generation. Dora v0.5.0 uses message format v0.8.0 and rejects the currently published
Forge Nodes.

## 2. Configure the Registry

Configuration is serialized in camelCase and also accepts snake_case. A root-level `runtime` field
and legacy Forge URL selectors are rejected; the Gateway URL comes only from an active Skill
manifest. The current schema has one field:

```json
{
  "resourceRegistry": {
    "url": "https://paos-resource-platform.dev.x-era.com"
  }
}
```

The Registry URL can also be supplied with `PAOS_RESOURCE_REGISTRY_URL`; an empty URL permits only
local bundles or an explicit static index. Starting PAOS never downloads a Skill.

## 3. Install and run a Skill Runtime

Use a configured Registry or a schema-v3 static package index:

```bash
paos skill search <skill-name>
paos skill install <skill-name>
# or: paos skill install <skill-name> --index /path/to/index.json
# or: paos skill install /path/to/<skill-name>-<version>.tar.gz --local

paos skill list
paos skill inspect <skill-name>
paos skill start <skill-name> --profile <profile>
paos skill status <skill-name>
```

`install` verifies archive size, SHA-256, the embedded file inventory, manifest v2, and locked
Nodes before atomically replacing a Skill. A verified Skill lock supplies a Node digest when the
Registry omits that duplicate field; the Node download size is resolved before transfer.

Before Dora starts, a Bundle may run `start.sh` as
`bash <bundle>/start.sh <skill-name> <skill-version>` with terminal stdio inherited. These Bundles
require Bash on `PATH`; a missing Bash or non-zero hook exit records `failed` and prevents Dora from
starting. After the hook succeeds, PAOS launches the named Dora profile and checks Gateway `/tools`
and every required Tool context. Overlapping lifecycle changes for the same Skill are rejected
immediately. Inspect lifecycle output with `paos skill logs <skill-name>`; stop with
`paos skill stop <skill-name>`.

Node artifacts can be managed independently:

```bash
paos forge-node install <skill-name> <node-id>
# or install an independently obtained local archive
paos forge-node install <skill-name> <node-id> --archive /path/to/<node>.tar.gz
paos forge-node verify <skill-name> <node-id>
```

Concrete Forge Skills, Nodes, models, and simulator assets are distributed separately from
PhyAgentOS and installed only when needed.

## 4. Start a managed Runtime

Start the managed Skill Runtime/Gateway before the agent host uses an installed robot Skill.
`paos skill start` checks the Dora CLI and starts the local Dora coordinator and daemon when they
are not already ready.

```bash
paos skill start <skill-name> --profile <profile>
paos skill status <skill-name>
```

The agent host obtains the Gateway URL only from the explicitly active Skill manifest. It then uses
`forge_tool_context`, `forge_tool_query`, and the Action/Session routes through the Forge Tool API.

## 5. Inspect Tool context

Before a Tool call, read the Tool context. It returns the ToolSpec together with live binding,
readiness, endpoint status, and robot frame information. Callers must use the exact input schema
and must not infer frame or unit conventions.

The active Skill workflow declares the allowed Tool IDs and their Query, Action, or Session
semantics. Do not substitute a similar-looking Tool that is absent from its binding.

## 6. Query, Action, and Session

A diagnostic Query uses the same Tool API as a task-bound Query. Action and Session calls return
asynchronous invocation identities:

1. Read the Tool context and confirm semantics and readiness.
2. Invoke the endpoint operation with the declared arguments.
3. Reconcile every asynchronous invocation by its returned `invocation_id`; never invent or retry
   it after an unknown admission.
4. Stop an owned Session through the Session stop route.

Admission, pending results, and cancellation acceptance are not completion. For uncertain effects,
inspect physical state before deciding whether another action is safe.

## 7. Cancellation and unknown outcomes

A cancel request confirms only control-message handling. Continue checking status/result until
Gateway reports a known terminal result. `unknown` and local timeout are terminal for accounting
but do not prove physical stop.

Runtime stop remains gated while uncertain invocations or Sessions are tracked unless an operator
deliberately uses `--force`.

## 8. Persistence and retention

```text
~/.PhyAgentOS/
├── skills/<skill>/
├── cache/
├── forge_runtime/
├── run/skills/<skill>.json
└── logs/skills/
```

Back up Runtime state and lifecycle logs while PAOS is stopped. Host-owned task records and
artifact directories belong to the host's own data policy.

## 9. Troubleshooting

| Symptom | Check |
|:--------|:------|
| Registry URL rejected | Set `resourceRegistry.url` or `PAOS_RESOURCE_REGISTRY_URL` to an HTTP(S) URL. |
| Skill will not install | Confirm Skill bundle metadata has size and SHA-256, every Node lock has a SHA-256, and each Registry/index Node resolves to a sized direct download. |
| Skill will not start | Run `paos skill status` and `paos skill logs`; verify Dora, dataflow paths, assets, nodes, and Gateway `/tools`. |
| Dora reports message format v0.7.0 versus v0.8.0 | Stop the mismatched coordinator/daemon, install Dora CLI v0.4.1, verify `dora-message: 0.7.0`, then start the Skill again. |
| Action result is pending | Continue status/result reconciliation using the same `invocation_id`. |
| Action result is unknown | Inspect Gateway, Dora, and physical state; do not retry blindly. |

## Next reading

- [Forge Configuration Reference](04-forge-configuration-reference.md)
- [Operations Manual](../user_manual/README.md)
- [Forge Tool API Integration Contract](../forge/README.md)
