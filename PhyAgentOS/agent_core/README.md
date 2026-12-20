# PAOS agent Core

Host/Core execution core for the built-in PAOS Agent. It owns the JSONL
protocol, the session adapter, and the Host tool bridge.

The upstream agent-runtime source is kept under `../agent/` and wired into this
workspace. It supplies the session, model, compaction, retry, and extension APIs
used by `agent_core`. The PAOS adapter uses upstream session and resource APIs,
compaction, retry and overflow recovery, tool extensions, and model runtime.

## Build

Requirements: Node.js >= 22.19.0 (verified with Node 24.22.3) and npm.

From the repository root, one entry point is enough:

```bash
bash scripts/build_agent_core.sh
```

The script installs the pinned workspace dependencies, hydrates the model
catalog when `agent/packages/ai/src/providers/data` is missing, builds the upstream
runtime packages, then builds the PAOS model and core packages and bundles
the worker. It produces:

- `PhyAgentOS/agent_core/dist/worker.mjs`
- `PhyAgentOS/agent_core/dist/THIRD_PARTY_NOTICES.txt`

Manual equivalent:

```bash
cd PhyAgentOS
npm ci --ignore-scripts
npm run generate-models -w @earendil-works/pi-ai
npm run build:agent-runtime
npm run build
npm test
```

## Layout

- `src/protocol.ts` — Host/Core wire types and validation
- `src/loop.ts` — PAOS Host/Core adapter around the session runtime
- `src/model_runtime.ts` — builds the model runtime from PAOS model config
- `src/worker.ts` — stdin/stdout entry point
- `src/index.ts` — public adapter exports
- `test/` — protocol, loop, compaction, session persistence, provider, and
  tool-bridge tests
- `scripts/build-bundle.mjs` — esbuild bundle plus license notices
- `../agent/` — restored upstream runtime source (MIT; provenance is recorded there)

## Runtime

```bash
node PhyAgentOS/agent_core/dist/worker.mjs
```

The worker speaks newline-delimited JSON on stdin/stdout and writes diagnostics
to stderr. Besides `open` / `prompt` / `refresh` / `tool_result` / `abort` /
`close`, the protocol supports thinking deltas, lightweight assistant display
projections, retry and compaction events, `steer`, `follow_up`, and manual
`compact`. Each JSONL line has an explicit 64 MiB UTF-8 byte bound on both
sides; over-limit lines fail clearly instead of being truncated.

The Core session is the sole authority for model context, persistence,
recovery, compaction, retries, and request history. The Host persists an
explicit `conversation_id` -> `core_session_id` binding in its conversation
record and keeps a user-visible display record plus audit data (tool calls and
results, approval decisions, token usage/errors, and the Core session
reference). Core session records remain JSONL session files under the supplied
`agent_dir/sessions`. A bound conversation opens exactly that Core session and
fails clearly if it is missing, corrupt, or belongs to another conversation.
An unbound legacy Host-only conversation is migrated once with an explicit
`host_conversation_v1` source/version marker (marked lossy); if a usable Core
session already exists it wins and the Host display history is retained
without overwriting Core.

The Host owns PAOS conversation files and Forge/Skill approval. The Core stores
runtime session records as JSONL under the supplied `agent_dir/sessions`, injects Host
`system_context` per request, and bridges Host tool declarations to runtime
custom tools.

Full Core-owned model history can be retrieved on demand through the read-only
`session_export` request / `session_export_result` response. Requests name the
bound `conversation_id` and `core_session_id` plus an optional cursor and
`max_entries`/`max_bytes` bounds (Core defaults: 20 entries and 8 MiB; caps: 200
entries and 32 MiB). Export returns full model messages including thinking,
tool calls, and tool-result details; it never modifies Host display history or
Core model context, and leaves the session files untouched. Built-in coding tools are disabled unless `coding_tools` is true;
when enabled, every local tool call is reported to the Host and written to a
per-conversation `*.coding-tools.jsonl` audit file. Read-only tools are Host-audited
without approval; `bash`, `edit`, and `write` require approval for each direct or
nested call (including calls made from code-mode scripts). These local operations remain
separate from the Forge AgentTask journal, which records Gateway task operations.
Skills, prompt templates,
extensions, and built-in MCP/codemode/tool-search extensions load from the PAOS
`agent_dir` (`mcp.json`, `skills/`, `extensions/`, `prompts/`, `models.json`,
`auth.json`). Untrusted project-local agent resources are not loaded.

The bundle copies `codemode-worker.js`, `photon_rs_bg.wasm`, and
`quickjs.wasm` next to `worker.mjs` so packaged installs do not need
`node_modules`.

## Upstream source

The restored upstream sources come from `earendil-works/pi` at commit
`d4760131efe0740b9b7f7ad1f126734b96a011c0` (also the `a40d862` import baseline)
under `../agent/`; see `../agent/UPSTREAM.md`. The PAOS workspace builds the
Agent runtime packages (`schema`, `telemetry`, `ai`, `agent`, `tui`, `mcp`,
`codemode`, `coding-agent`); the restored `chord`, `durable`, `env`, `evals`
packages and `apps/` are kept as upstream source only and are not part of the
PAOS default build or wheel.

All retained upstream source is MIT licensed; the license text is reproduced in
the generated `dist/THIRD_PARTY_NOTICES.txt`.
