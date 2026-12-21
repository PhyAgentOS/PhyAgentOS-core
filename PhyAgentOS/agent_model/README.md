# PAOS agent model

Model types and helpers for the PAOS Agent. It owns the shared PAOS model
configuration, provider protocol, schema validation, and fake-response
conversion.

The Core runtime (`agent_core/src/model_runtime.ts`) builds the full agent runtime
`ModelRuntime` from that configuration: `fake` and `openai-compatible`
providers plus all built-in provider catalogs, OAuth credential types, custom
providers from `models.json`, reasoning/thinking levels, image input limits and
resizing, and provider protocols.

## Build and test

The package is built as part of the `PhyAgentOS` workspace:

```bash
cd PhyAgentOS
npm run build:model
npm run test -w @paos/agent-model
```

## Upstream source

Runtime source was migrated from `earendil-works/pi` commit
`d4760131efe0740b9b7f7ad1f126734b96a011c0` into this package and is maintained
as PAOS source. Its MIT license is retained in the Core package's
`licenses/pi-LICENSE` and listed in the Core bundle's `THIRD_PARTY_NOTICES.txt`.
