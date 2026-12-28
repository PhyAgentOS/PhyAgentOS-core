# PhyAgentOS Documentation

[English](README.md) | [简体中文](README_zh.md)

**PhyAgentOS Core v1.2.0 · 2026-11-22**

The user manual covers installation, Forge Tools, and Skill runtime recovery. Developers can select
an extension mode in the [TrackB overview](user_development_guide/track_b/README.md) and use the
[Piper X example](user_development_guide/PIPER_X_DEMO.md) to integrate a robot arm. See the
[contribution guide](../CONTRIBUTING.md) for source review and resource registration.

## Core manuals

1. [Framework Introduction](en/01-framework-introduction.md): positioning, control-plane boundaries, execution and identity, lifecycle, and implemented scope.
2. [User Manual](en/02-user-manual.md): installation, Forge and Registry configuration, Skill/Node commands, runtime lifecycle, and troubleshooting.
3. [Core Developer Manual](en/03-developer-manual.md): Tool API client, Skill Runtime, Registry, installation, and testing.
4. [Forge Configuration Reference](en/04-forge-configuration-reference.md): exact configuration fields, Tool API routes, and Skill Runtime controls.

## Focused manuals

- [Release notes, news, and v1.x usage](releases.md): `v2.0.0` preview status and limitations, earlier news and release highlights, and how to use `v1.2.0` (paired with [CHANGELOG](../CHANGELOG.md)).
- [MuJoCo Quickstart](quickstart-mujoco.md): simulation setup, joint and end-effector control, and shutdown recovery.
- [FAQ](FAQ.md): Resource Registry downloads, configuration examples, and runtime recovery.
- Choose policy profiles for RoboTwin, LIBERO and CALVIN, use the RoboDojo π0.5 developer package, and look up evaluation protocols and results. [Benchmark Skill guide](benchmarks.md#benchmark-skills)
- [Operations Manual](user_manual/README.md): preflight checklist, startup order, reconciliation, cancellation, restart recovery, backup, and failure layers.
- [Docker Deployment Guide](user_manual/DOCKER.md): Docker image for the `paos` Forge/Skill CLI.
- [Skill ecosystem guide](user_development_guide/skill_ecosystem/README.md) covers device and policy integration, packaging, profiles and local validation.
- [Bundle and Tool Integration Reference](user_development_guide/README.md): ToolSpec and manifest-v2 examples, startup hooks, Bundle packaging, the local loop, and conformance checks.
- [Forge Tool API Integration Contract](forge/README.md): Query/Action/Session, ToolInvocation, evidence, and Skill Runtime contracts.
- [TrackB framework guide](user_development_guide/track_b/README.md).
- [Piper X development demo](user_development_guide/PIPER_X_DEMO.md).

## Suggested reading paths

| Goal | Suggested path |
|:-----|:---------------|
| Understand the Forge execution boundary | [Framework Introduction](en/01-framework-introduction.md) → [Forge Integration Contract](forge/README.md) |
| Install and run the `paos` CLI | [User Manual](en/02-user-manual.md) → [Configuration Reference](en/04-forge-configuration-reference.md) |
| Operate a long-running Runtime | [Operations Manual](user_manual/README.md) |
| Deploy quickly with Docker | [Docker Deployment Guide](user_manual/DOCKER.md) |
| Add a new robot action in Gateway | [TrackB development manual](user_development_guide/track_b/SKILL_DEVELOPMENT.md) → [Node protocols](user_development_guide/track_b/PROTOCOLS.md) |
| Develop, package and submit a Forge Skill | [TrackB Skill development](user_development_guide/track_b/SKILL_DEVELOPMENT.md) → [Bundle reference](user_development_guide/README.md#5-package-publish-and-close-the-local-loop) |
| Change the Tool API client or Runtime | [Core Developer Manual](en/03-developer-manual.md) → [Forge Integration Contract](forge/README.md) |

## Documentation ownership

- Core developer manual: modules, Tool API client, installation, Runtime, and tests.
- Forge Tool API contract: canonical HTTP routes, identities, and invocation semantics.
- TrackB: Node protocols, source catalog, assembly relationships, and Skill development modes.
- Bundle and Tool integration reference: schemas, manifest, startup hooks, packaging, and conformance.
- Operations and Docker manuals: deployment and runbooks.

## Runtime and compatibility boundaries

PAOS supports Forge Query, Action, and Session through `/tools` and `/invocations`. Physical
execution is owned by Gateway ToolInvocation and ToolEndpoint. Skill Runtime manages manifest-v2
Bundles and named Dora profiles; it is distinct from the removed Markdown queue Runtime. Registry
downloads are explicit and digest-verified.
