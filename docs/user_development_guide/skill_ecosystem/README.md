# PhyAgentOS Skill ecosystem guide

[English](README.md) | [简体中文](README_zh.md)

Use this guide to run a Skill, integrate a device or a policy, and prepare a reusable Node for distribution. The worked example targets **PhyAgentOS Core v1.2.0, Forge 1.x and Skill manifest v2**.

## Choose a starting point

| Goal | Reading path | What to verify |
| --- | --- | --- |
| Run an existing Skill | [Installation and validation](09-validation.md) → [Tool results](06-tools.md) | Discover a Tool, obtain its result and stop the runtime |
| Change a device or model | [Profiles](07-skill.md) → [Composition](08-composition.md) | Each profile starts separately and preserves the interface used by existing callers |
| Ship a reusable Node | [Interfaces](02-node.md) → [Devices](03-devices.md) or [Policies](04-policy.md) → [Packaging](05-build.md) | Install the archive independently on the target platform |
| Build and distribute a Skill | [Architecture](01-architecture.md) → [Tools](06-tools.md) → [Bundle layout](07-skill.md) → [Validation](09-validation.md) → [Release](10-release.md) | Another developer can reproduce a task from the archive, documented dependencies and instructions |

## Try it on a CPU

The [planar distance example](../../../example/planar-distance/README.md) runs two processes on Linux x86_64. The Gateway accepts a Query and the provider computes the distance from two offsets. The example includes source, configuration, packaging and a verification script for local installation.

```text
Caller  ── geometry.distance ──▶  Gateway  ── ToolMessage ──▶  Provider
        ◀── distance_m = 5.0 ──           ◀── ToolResult  ──  (3, 4)
```

## Chapters

| Chapter | Question |
| --- | --- |
| [01 Runtime architecture](01-architecture.md) | Who defines the capability, Node, process and artifact? |
| [02 Node interfaces](02-node.md) | How do I define ports, data semantics and the Node lifecycle? |
| [03 Devices, perception and motion](03-devices.md) | How do I connect cameras, lidar, robots, controllers and simulators? |
| [04 Policies and benchmarks](04-policy.md) | How do policies, solvers and evaluation environments interact? |
| [05 Building Nodes](05-build.md) | Which dependencies should the archive and the host provide? |
| [06 Gateway and Tools](06-tools.md) | How do I register, invoke and stop a capability? |
| [07 Skill layout](07-skill.md) | How do I write the manifest, profiles, workflow and startup hook? |
| [08 Composition and substitution](08-composition.md) | Which files change when I replace a component? |
| [09 Validation and troubleshooting](09-validation.md) | How do I verify a release candidate and diagnose failures? |
| [10 Registration and release](10-release.md) | Which materials and evidence go with a version? |
| [11 Source and version index](11-sources.md) | Where are the reference implementations and compatibility notes? |

## Working materials

- Agree on the [Node contract](templates/node-contract.md) with upstream and downstream developers.
- Keep a [validation record](templates/release-record.md) with each release candidate.

The [Core v1.2.0 integration reference](../README.md) provides the protocol and CLI baseline. Adapt the example names, ports, queue sizes and timeouts to your application.

This guide focuses on local development and validation. Platform administrators handle resource registration and publication. See the [contribution guide](../../../CONTRIBUTING.md) for current access.
