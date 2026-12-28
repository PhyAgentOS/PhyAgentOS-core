# 09 · Validation and troubleshooting

[English](09-validation.md) | [简体中文](09-validation_zh.md) · [Skill ecosystem guide](README.md)

Aim for another developer to reproduce a task in the declared environment from the public materials. Use an isolated account, container or VM. Record system versions and hardware. Bind each test run to a specific archive and profile.

## Run an existing Skill

Choose an OS and hardware compatible with the artifacts. To use this guide's Core version and Forge 1.x artifacts, prepare a fresh working directory.

```bash
python3.11 -m venv .venv
source .venv/bin/activate
python3 -m pip install PhyAgentOS-ai==1.2.0 dora-rs-cli==0.4.1 dora-rs==0.4.1
paos --version
dora --version
```

Check `dora-cli 0.4.1` and `dora-message 0.7.0` against the [Core user manual](../../en/02-user-manual.md). The `dora-rs-cli` distribution provides the command-line executable and `dora-rs` provides the Python Node API. Prepare external models, device SDKs and dedicated runtimes as documented for each Node.

With a configured Registry, find a Skill using `paos skill search`. Set `SKILL`, `VERSION` and `PROFILE` to its published name, version and profile.

```bash
paos skill search "$SKILL"
paos skill install "$SKILL" --version "$VERSION"
paos skill inspect "$SKILL"
paos skill start "$SKILL" --profile "$PROFILE"
paos skill status "$SKILL"
```

Confirm the profile, Dora flow, Gateway and required Tool contexts are ready. Follow `SKILL.md` to run a task and verify its outcome, then run `paos skill stop "$SKILL"`. For local development, use the [local installation exercise](../../../example/planar-distance/README.md).

## Validate your own archive

### 1. Build and inspect

In a workspace with Core and its packaging dependencies, set `CORE_DIR` to the matching checkout and `SOURCE` to the directory containing `skill.yaml`. Keep build outputs outside the Skill source tree.

```bash
python3 "$CORE_DIR/scripts/package_skill.py" "$SOURCE" --output-dir dist/skills
archive="dist/skills/$SKILL-$VERSION.tar.gz"
tar -tzf "$archive"
sha256sum "$archive"
wc -c < "$archive"
```

The [official packager](../../../scripts/package_skill.py) generates `archive-manifest.json` with the path, size and SHA-256 for every other regular file, then validates the archive. Inspect the root layout, profiles, Node locks and resource downloads. Keep only runtime files in the Bundle.

### 2. Install in a clean environment

```bash
paos skill install "$archive" --local
paos forge-node verify "$SKILL" "$NODE_ID"
paos skill inspect "$SKILL"
paos skill start "$SKILL" --profile "$PROFILE"
paos skill status "$SKILL"
```

Use each `artifacts.nodes` key as `NODE_ID`. With local Nodes, run `paos forge-node install "$SKILL" "$NODE_ID" --archive "$NODE_ARCHIVE"` before `verify`. Test from outside the development directory. Record cold-start time and the first real request.

### 3. Check behavior and recovery

| Layer | Exercise | Evidence |
| --- | --- | --- |
| Discovery | Read `/tools` and each `/tools/{tool_id}/context` | Expected Tool, semantics, Endpoint and readiness |
| Representative task | Use an input with a known outcome | Outputs agree with physical feedback, simulation or a reference calculation |
| Invalid inputs | Omit fields, change types and exceed limits | Recognizable errors and expected device state |
| Lifecycle | Query across a lease interval, stop, restart and repeat | Renewal works, prior state is cleared and resources can be acquired again |
| Cancellation and recovery | Request cancellation or stop for a supported operation | Terminal state, effects and execution record agree |
| Agent orchestration | Ask a configured Agent to follow the workflow | Task binding, Tool sequence, results and success criteria can be traced |
| Public installation | Install by public name in a separate environment | Version, digest, profile and results match the candidate |

To check the Agent path with the running example and a configured model, use this prompt. Inspect the Tool records for `geometry.distance`, then verify the number and unit in the answer.

```bash
paos agent -m "Use planar-distance with offsets dx_m=3 and dy_m=4 metres in the same frame. Report the Tool result and unit."
```

### 4. Stop and retain evidence

```bash
paos skill logs "$SKILL"
paos skill stop "$SKILL"
paos skill status "$SKILL"
```

Record shutdown state, terminal results, device or Session cleanup, task outcome and evidence locations. Fill out a [validation record](templates/release-record.md) for each tested profile.

## Diagnose symptoms

| Symptom | Inspect first | Next step |
| --- | --- | --- |
| Digest mismatch | Actual download size and SHA against the lock | Retrieve the original artifact. Rebuild and version changed content |
| `unavailable binaries` | `required_binaries`, `entrypoint` and archive root | Check names and executable bits. Run `forge-node verify` on each lock |
| Long `starting` state | `start.sh`, model cache and Dora logs | Separate download, model loading and first-frame waits. Tune timeouts from measurements |
| `ModuleNotFoundError` or shared library error | Launcher interpreter, frozen tree, glibc and drivers | Review the [build strategy](05-build.md) and run a real request with a fresh cache |
| Gateway reachable, Tool missing | Endpoint and operation names, ports and registration reply | Match `providers` with `specs` and observe renewal |
| Tool listed, context pending | `requirements`, images, joint state and policy Session | Trace missing requirements to their producers and timestamps |
| Wrong actions in the second episode | Instructions, episode ID, frame order and chunk cache | Wait for reset acknowledgment and replay delayed frames |
| Runtime stop blocked | AgentTask, active Actions and Session ownership | Retrieve results or end owned Sessions, finalize the task and recheck |

Continue to [registration and release](10-release.md).
