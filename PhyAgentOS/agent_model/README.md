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

## Third-party license

The runtime includes MIT-licensed upstream source. Its copyright and permission
notice is retained in the Core package's `licenses/pi-LICENSE` and reproduced in
the Core bundle's `THIRD_PARTY_NOTICES.txt`.
