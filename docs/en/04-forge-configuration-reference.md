# Forge Configuration Reference

> Applies to PhyAgentOS 1.2.0 and the unified Forge Gateway Tool API.

## 1. Location and naming

The default file is `~/.PhyAgentOS/config.json`. The `paos` CLI reads it on demand and uses
built-in defaults when it is absent. Pydantic models accept camelCase and snake_case; the CLI
writes camelCase.

A root-level `runtime` field is explicitly rejected:

```text
legacy `runtime` configuration is unsupported; remove it
```

Legacy Forge execution selectors (`enabled`, `baseUrl`, and `apiVersion`, including snake_case
forms) are also rejected. Runtime selection and the Gateway URL come from an installed Skill
manifest and an explicitly started profile.

## 2. `resourceRegistry`

| JSON field | Type | Default | Constraint and meaning |
|:-----------|:-----|:--------|:-----------------------|
| `url` | string | `https://paos-resource-platform.dev.x-era.com` | HTTP(S) Resource Registry. `PAOS_RESOURCE_REGISTRY_URL` overrides it; an empty value permits only local bundles or an explicit static index. |

This is the only configuration field. Timeouts, evidence policy, and task settings are owned by the
agent host. The Registry is queried only by explicit `paos skill search/install/update` or
`paos forge-node install` commands. Starting PAOS never downloads a Skill.

```json
{
  "resourceRegistry": {
    "url": "https://paos-resource-platform.dev.x-era.com"
  }
}
```

## 3. Forge Tool API client

The core client supports Tool discovery/context and the Query, Action, and Session transport
routes:

```text
GET  /tools
GET  /tools/{tool_id}
GET  /tools/{tool_id}/context
POST /tools/{endpoint_id}/{operation}:invoke
GET  /invocations/{invocation_id}
GET  /invocations/{invocation_id}/result
POST /invocations/{invocation_id}/cancel
POST /invocations/{invocation_id}/stop
```

`invocation_id`, `attempt_id`, `tool_id`, and `endpoint_id` are distinct identities. A response may
be pending; admission or cancellation acceptance is not completion.

## 4. Skill Runtime controls

Skill Runtime paths are managed by PAOS data-path helpers rather than additional config fields.
Use `paos skill search/install/update/remove/list/inspect/start/status/logs/stop` for Bundle and
Runtime lifecycle and `paos forge-node install/verify <skill-name> <node-id>` for independently
locked nodes. Pass `--archive <path>` to install a separately obtained Node without Registry
access.

Starting a profile requires Dora CLI on `PATH` (v0.4.1 with `dora-message` v0.7.0 is the current
Forge Skill compatibility baseline), validates required binaries, assets, environment variables,
Gateway `/tools`, and the Tool list the started profile resolves:
`profiles.<name>.required_tools` when it is present, otherwise the manifest-wide
`required_tools`. RuntimeManager starts local Dora services when needed. An active Runtime's
manifest `gateway_url` is the Tool API URL used by the host.

## 5. Configuration checks

```bash
paos skill list
paos skill inspect <skill-name>
paos skill status <skill-name>
```

`paos skill status` reconciles persisted Runtime state with Dora and Gateway health. It does not
replace live Tool inspection through the Tool API client.

## Next reading

- [User Manual](02-user-manual.md)
- [Core Developer Manual](03-developer-manual.md)
- [Operations Manual](../user_manual/README.md)
- [Unified Forge Tool API Contract](../forge/README.md)
