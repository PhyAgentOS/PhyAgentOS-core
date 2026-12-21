# Changelog

All notable changes to PhyAgentOS are documented here. Categories follow Keep a Changelog.

## [Unreleased]

### Added

- Opt-in `agents.evolution.promotionMode="probation"`: promoted Skill revisions enter a canary probation and are adopted after `probationMinSuccesses` independent successes or auto-reverted to the archived baseline after `probationMaxFailures` failures within a `probationWindowEpisodes` sliding window. Outcomes are attributed by document digest, counted once per root task, and the gate fails open. The default `guarded_auto` behavior is unchanged. [Skill evolution](docs/en/05-agent-experience-and-skill-evolution.md#opt-in-probation-canary-mode)

## [v1.2.0] - 2026-11-22

DeepSeek Harness integration, benchmark policies and runtime recovery.

### Added

- Run Forge Skills from a DeepSeek Harness conversation with `@x-era/dsh-forge` 0.2.0. Search and install Skills, select a profile, start the runtime, call Gateway tools and read invocation results. [DSH plugin](https://github.com/PhyAgentOS/PhyAgentOS-DSH-Plugin)
- Choose from 18 policy profiles in three public Registry Skills. RoboTwin 2.0 offers five profiles, LIBERO eleven and CALVIN two. The RoboDojo π0.5 developer package supports bottle disposal, stopping at episode boundaries and consecutive episodes in one policy process. [Benchmark Skills](docs/benchmarks.md#benchmark-skills)
- Control a simulated Piper arm, record an MP4 and edit a Dora recorder Node in the bilingual [Piper walkthrough](example/beginner-simulation/README.md).

### Changed

- Core uses the hosted resource Registry for Skill and Node downloads. Set `PAOS_RESOURCE_REGISTRY_URL` to select a Registry for the current process. [Configuration](docs/FAQ.md#resource-registry)
- Stable GitHub Releases publish their wheel and source distribution to PyPI. The release workflow compares SHA-256 digests and installs the published wheel in a clean Python environment.

### Fixed and improved

- Conversation archives process long histories in chunks and persist checkpoints. `/new` backs up the full session before opening a new conversation.
- `paos skill reconcile <skill>` looks up retained Action and Session invocations by identity. Runtime shutdown checks Dora flow termination and tracks the Linux processes owned by each runtime generation.

[Full comparison with v1.1.1](https://github.com/PhyAgentOS/PhyAgentOS-core/compare/v1.1.1...v1.2.0)

## [v1.1.1] - 2026-10-23

Skill development, execution reliability and the Opper gateway. Changes since v1.1.0.

### Added

- Opper as an OpenAI-compatible gateway, with provider selection, environment
  credentials and model identifiers preserved in routed requests.
- Bilingual Track B development guides and an independent Piper X simulation
  Skill example covering model conversion, original Node locks, packaging,
  and validation with its recorded runtime baseline.
- Bilingual contribution guides, MuJoCo Quickstart GIFs, and a GOSIM Shenzhen
  2026 announcement.

### Changed

- Local workflow-document and Node-executable modifications produce warnings
  during task creation and Runtime startup. Bindings freeze the activated
  workflow document hash and experience records use it for attribution.
- Consolidate bilingual manuals, developer references and documentation
  navigation while retaining benchmark documentation links.
- Synchronize package, CLI, bundled bridge, Docker, release-build defaults,
  README and current documentation versions to 1.1.1.

### Fixed

- Keep explicit Node verification and install-cache acceptance strict for
  modified executables, and retain Skill/Runtime version compatibility checks.
- Record structured Gateway rejections known to occur before Action dispatch
  as failed, allowing a later retry without the unknown-execution guard.
  Timeouts, transport failures and identified remote invocations remain unknown.
- Exclude pre-dispatch rejections from task finalization and cancellation
  execution facts; a task with no executed calls still fails. Structured
  admission rejection codes require Forge Gateway 1.1.2 or newer; older
  unstructured responses retain conservative handling.
- Add regression coverage for Opper routing, local Node modifications and
  pre-dispatch Action rejection handling.

[Full comparison: v1.1.0...v1.1.1](https://github.com/PhyAgentOS/PhyAgentOS-core/compare/v1.1.0...v1.1.1)

## [v1.1.0] - 2026-10-09

Provider management, Skill Runtime and governed interactions. Changes since v1.0.0.

### Added

- Centralized provider management with configuration, testing, authentication,
  model discovery, saved model selection and per-session runtime overrides.
- Direct OpenAI Responses API support, including tool calls, multimodal input,
  reasoning effort and integration with the Forge verifier.
- Requesty, Cheaper Inference and API Route as OpenAI-compatible gateways.
- `directory_tar_gz` Forge Node packages for executables with bundled runtime
  dependencies and validated internal relative symbolic links.
- An opt-in interaction foundation connecting AgentTask, Session, multi-step
  decisions, independent root verification and one deduplicated experience
  episode, backed by frozen bindings, a persistent Runner and a Supervisor.

### Changed

- Skill profiles support startup timeouts and `required_tools` overrides; startup
  hooks receive profile, Python and Skill context for LIBERO 0.3.4 prerequisites.
- Custom and Responses providers support configurable timeouts and retries,
  with improved `max_completion_tokens` compatibility.
- Failed model completions return explicit errors while retaining user input
  and completed tool exchanges without storing error text as assistant history.
- Ordinary and interactive tasks reject new Query, Action and Session intents
  after cancellation is persisted or the task leaves the executing state.

### Fixed

- Preserve valid cron jobs when individual records are malformed; quarantine
  unreadable stores and refuse to overwrite them if quarantine fails.
- Parse Dora JSON and NDJSON status output and inject profile environments into
  rendered dataflow nodes to avoid stale flow and daemon-environment effects.
- Improve archive path containment, symbolic-link validation, image-path cleanup
  and compatibility across providers.
- Pin Runtime identity for interaction dispatch, discard late decisions after
  cancellation, prevent automatic retransmission of uncertain operations and
  retain resource guards until outstanding execution is reconciled.
- Expand regression coverage and build checks; improve bilingual documentation,
  Piper and LIBERO-10 quickstarts, and benchmark scope and result reporting.

[Full comparison: v1.0.0...v1.1.0](https://github.com/PhyAgentOS/PhyAgentOS-core/compare/v1.0.0...v1.1.0)

## [v1.0.0] - 2026-08-30

Initial stable release of PhyAgentOS.

### Security

- Upgraded `@whiskeysockets/baileys` to `7.0.0-rc14` to address
  `CVE-2026-48063` / `GHSA-qvv5-jq5g-4cgg`, and locked the Bridge dependency graph.

## [v0.2.3] - 2026-08-27

PhyAgentOS can run independently distributed Forge Skills through a task-scoped, immutable
Skill/Runtime/ToolSpec binding while keeping Gateway as the execution authority.

### Added

- Added first-class Query, Action, and Session Tool API lifecycles, including Session ownership,
  status/result reconciliation, and owned stop behavior.
- Added activation-time binding previews and task-time frozen bindings containing exact Skill
  version, manifest and workflow hashes, Runtime/Gateway identity, ToolSpec hashes, and Node locks.
- Added crash recovery that reconciles persisted invocation IDs using reads only, plus
  version-scoped Forge experience and Lessons.
- Added deterministic Skill bundle packaging and exact single-executable Node archive locks.
- Added the optional Bundle startup hook
  `bash <bundle>/start.sh <skill-name> <skill-version>` and supplies `PAOS_SKILL_NAME` and
  `PAOS_SKILL_VERSION` to rendered dataflows and Dora process environments.

### Changed

- Forge Gateway selection now comes only from one explicitly started, healthy installed Skill
  Runtime; static `forge.enabled`, `forge.baseUrl`, and `forge.apiVersion` selectors are rejected.
- Runtime state uses schema v2 so Runtime/Gateway identities, Session references, task bindings,
  and force-stop audit records are mandatory and stable across restarts.
- Action admission persists a PAOS-generated caller ID and intent before the remote request.
  Timeouts and unknown results cannot trigger an automatic POST retry.
- Runtime stop and switching account for active invocations, Sessions, and task bindings; forced
  stop records an audit event.
- Resource Registry Skill lookup uses the name endpoint. `paos skill install --version` validates
  the downloaded manifest as a client-side constraint before Node resolution and installation
  commit; schema-v3 static indexes retain version selection.
- Runtime environment identity now covers the selected dataflow path and profile file digests, so
  configuration edits and dataflow-path changes rematerialize the environment.
- Expanded the bilingual integration guide with Bundle packaging, local validation, immutable
  Node/Bundle publication order, and Registry acceptance guidance.

### Fixed

- Forge Node downloads accept Registry responses that omit duplicate digest and size fields. The
  verified Skill lock remains the digest authority, while the direct-download endpoint supplies
  the content length before the archive is downloaded and checked.
- Documented the Dora CLI v0.4.1 and `dora-message` v0.7.0 Forge Skill compatibility baseline,
  version-pinned installation methods, PATH and lifecycle checks, and RuntimeManager's automatic
  local Dora service startup.
- Startup-hook failures, missing Bash, and execution errors now persist a `failed` lifecycle state
  and diagnostic log before Dora can start, rather than leaving stale or unstarted state.
- Start, stop, install/update commit, and removal now use a non-blocking cross-process lock per
  Skill, preventing overlapping lifecycle mutations while allowing automatic release on process
  exit.

### Removed

- Removed the concrete Forge Skill, simulation profile, and remote bundle-fetch helper from the
  PhyAgentOS distribution. Forge Skills and their nodes, models, and assets are installed
  independently when required.

### Security

- Skill and Node downloads require exact size and SHA-256 metadata, archive extraction remains
  bounded and link-safe, and mutations require task ownership plus live binding revalidation.
- Unknown remote effects retain Runtime safety guards until explicit operator resolution.

## [v0.2.2] - 2026-08-21

PhyAgentOS now uses one Forge Query/Action Tool API execution plane while retaining Agent verification, experience, evolution, and the existing general-purpose tool platform.

### Added

- Added the AgentTask lifecycle tools `forge_task_create`, `forge_task_get`, `forge_task_begin_revision`, `forge_task_finalize`, and `forge_task_cancel` with one global non-terminal task, immutable PlanRevisions, bound Query records, Action invocation references, evidence, and aggregate verification.
- Added the Forge Tool API tools `forge_tool_context`, `forge_tool_query`, `forge_tool_start_action`, `forge_tool_action_status`, `forge_tool_action_result`, and `forge_tool_cancel_action` for bound and unbound Query/Action calls.
- Added the manifest-v2 Skill Runtime, catalog, archive validation, transactional installation, persistent runtime state, Resource Registry support, and `paos skill` / `paos forge-node` lifecycle commands.
- Added the built-in `move-arm-by-ee` v0.2 Skill with a MuJoCo profile, relative-pose Query, motion Action, gripper Action, ToolSpecs, and independently locked Forge nodes.
- Added backward-compatible AgentTask, PlanRevision, ToolInvocation, and attempt references to task experience and evolution records.

### Changed

- Robot execution now follows `AgentTask-bound or unbound call → ForgeToolClient → Gateway /tools → ToolInvocation → ToolEndpoint → Dora/robot`; operation `max_concurrency` remains the execution concurrency authority.
- Task verification now aggregates all calls bound to one AgentTask. A recovery verdict appends a bounded PlanRevision to the same task and continues through the existing verification and evolution policies.
- Skill discovery now combines workspace, installed, and built-in Skills. A healthy active Runtime contributes availability and its manifest `gateway_url` takes precedence over `forge.baseUrl`.
- `ForgeConfig` now represents `forge-tool-api.v1`; Resource Registry configuration is available through `resourceRegistry.url` or `PAOS_RESOURCE_REGISTRY_URL` and never triggers an implicit unconfigured download.
- Existing Agent tools, dynamic MCP tools, verification contracts, experience storage, evolution storage, and Skill activation remain available with their existing contracts.

### Removed

- Removed the PAOS Forge Session execution path and the seven Session-specific Agent tools: `forge_execute_task`, `forge_get_session`, `forge_cancel_session`, `forge_get_context`, `forge_reset`, `verify_forge_session`, and `create_replanned_forge_session`.
- Removed the built-in `pipergo2-demo`; `move-arm-by-ee` is the maintained robot Skill example.

### Fixed

- Cancellation acceptance, local timeout, and `unknown` invocation outcomes no longer imply that physical execution stopped and do not trigger blind retries.
- Skill and node installation now verifies SHA-256 metadata, blocks path traversal and unsafe links, validates locked node digests, and rolls back incomplete replacements.

### Security

- Runtime artifacts require verified size and digest metadata before installation; archive extraction is bounded and atomic, and no Registry download occurs without explicit configuration.

## [v0.2.1] - 2026-08-14

PhyAgentOS can turn verified Forge task outcomes into scoped, auditable workflow experience and supply activated Skill Lessons to verification as bounded, non-authoritative advice without changing the Forge execution path.

### Added

- Added explicit `activate_skill(name, role)` activation with one primary Skill, optional supporting Skills, applicable scoped Lessons, and task-to-Skill attribution.
- Added versioned task-outcome, episode, assessment, Skill candidate, failure observation, Lesson cluster, abstraction-validation, and scoped-Lesson contracts.
- Added a crash-safe SQLite WAL experience ledger, asynchronous reflection jobs, structured evolution events, Skill revision history, and generated per-Skill Lesson projections.
- Added guarded Skill creation/update after independent semantic-success support, including managed workflow blocks, workspace overrides for built-in Skills, reload validation, atomic writes, and rollback.
- Added workflow-related failure eligibility, normalized observation clustering, independent root-lineage support, Lesson synthesis, and abstraction validation.

### Changed

- Skill summaries now direct the Agent to activate a matching workflow before tool execution when evolution is enabled; direct `SKILL.md` reads are not treated as activation.
- Learned Lessons are loaded dynamically with the activated Skill. The root `LESSONS.md` remains available as legacy/human-authored material but is no longer injected globally while evolution is enabled.
- Forge verification uses the active scoped Lessons frozen with the root task's explicit Skill activations. Evolution mode never reads root `LESSONS.md` for automatic verification or review, and tasks without an activated Skill receive no learned Lesson context.
- Verifier prompts treat Lessons as untrusted, non-authoritative workflow advice that cannot establish criterion status, replace execution evidence, or appear as evidence references.
- Failures caused by unsatisfiable tasks, verifier/evidence limits, infrastructure, user constraints, or uncertain attribution remain diagnostic-only.
- Built-in Skills remain immutable; promoted revisions are written as workspace overrides and only the PAOS-managed workflow block is replaced on later updates.

### Security

- Experience records redact endpoint-, credential-, path-, executable-ID-, and action-assignment-shaped data and persist only workflow structure, input field names, opaque evidence references, and immutable record references.
- Lesson and Skill policies reject task-specific answers, fixed coordinates/values, credentials, endpoints, Gateway IDs, Action Manifest copies, prompt injection, and instructions that bypass Forge or verification.
