# Frequently asked questions (FAQ)

[English](FAQ.md) | [简体中文](FAQ_zh.md) · [Back to the homepage](../README.md)

<a id="resource-registry"></a>
## Which Resource Registry should I use for Skill and Node downloads?

Core v1.2.0 downloads public Skill and Node bundles from
`https://paos-resource-platform.dev.x-era.com`. To select the Registry for a shell, set its API
origin:

```bash
export PAOS_RESOURCE_REGISTRY_URL=https://paos-resource-platform.dev.x-era.com
```

For a persistent setting, use `resourceRegistry.url` in `~/.PhyAgentOS/config.json`. Core reads a
populated `PAOS_RESOURCE_REGISTRY_URL` first, then the configuration file, then the built-in URL.
Public downloads support anonymous access.

Install the eleven-profile LIBERO release and inspect its runtime requirements:

```bash
paos skill install libero --version 0.3.9-ubuntu20.1
paos skill inspect libero
```

The `--version` option checks the version of the Registry bundle. To reproduce the six-profile
quickstart, download the archive from the `download_url` in its versioned Registry entry and
install it locally. [LIBERO 0.3.4 Registry entry](https://paos-resource-platform.dev.x-era.com/v1/skills/libero?version=0.3.4-ubuntu20.1) · [LIBERO quickstart](../example/quickstart/libero-quickstart.md)

```bash
paos skill install ./libero-0.3.4-ubuntu20.1.tar.gz --local
```

<a id="configuration"></a>
## Where can I find the configuration example?

Configure the Registry in `~/.PhyAgentOS/config.json`. [User manual](en/02-user-manual.md)

Core writes camelCase keys and also accepts snake_case input. `resourceRegistry.url` is the only
field; timeouts and evidence policy belong to the agent host.

```json
{
  "resourceRegistry": {
    "url": "https://paos-resource-platform.dev.x-era.com"
  }
}
```

Use `resourceRegistry.url` for a hosted registry or choose a local bundle or a static package index
at install time. Start the Skill explicitly with `paos skill start`.

<a id="session-memory"></a>
## How do I recover a Skill runtime after a restart?

Runtime state is persisted per Skill. Read the retained Action or Session invocation identities,
then query Gateway again rather than resubmitting. Inspect the Runtime with:

```bash
paos skill status <skill-name>
paos skill logs <skill-name>
```

An unresolved invocation remains protected and must not trigger a blind retry. Use
`paos skill stop <skill-name> --force` only after an operator has independently assessed the
physical system.

## Why does Dora reject my Nodes?

The current Forge Skill compatibility baseline is Dora CLI v0.4.1 with `dora-message` v0.7.0.
Dora v0.5.0 uses message format v0.8.0 and rejects those Nodes during registration. Stop the
mismatched coordinator/daemon, install the pinned CLI, and verify both versions with
`dora --version`.
