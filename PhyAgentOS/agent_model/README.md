# PAOS agent model

Model types and helpers for the PAOS Agent. It re-exports the full
`@earendil-works/pi-ai` package restored from `../agent/packages/ai` and owns
the shared PAOS model configuration types plus fake-response conversion.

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

The upstream source comes from `earendil-works/pi` at commit
`d4760131efe0740b9b7f7ad1f126734b96a011c0`, restored under `../agent/` and
MIT licensed. `THIRD_PARTY_NOTICES.txt` in the Core bundle lists the licenses of
everything included in the final worker.
