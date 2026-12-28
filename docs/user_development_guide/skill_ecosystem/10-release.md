# 10 · Registration and release

[English](10-release.md) | [简体中文](10-release_zh.md) · [Skill ecosystem guide](README.md)

Register the required Nodes first, obtain their publicly resolvable artifacts, then build the Skill referencing those exact artifacts. Under the [contribution guide](../../../CONTRIBUTING.md), developers validate locally and prepare the handoff. Platform administrators register and publish resources. The platform steps below apply to maintainers with the corresponding permissions.

## 1. Register a Node

The developer prepares the [Node archive](05-build.md), source URL, build instructions, runtime requirements and reproduction steps. The administrator selects Node in the developer workspace's resource registration form and checks the following fields.

| Field | Value |
| --- | --- |
| `name` and `version` | Stable resource name and version of this release |
| `display_name` | Optional Chinese display name, up to 80 characters |
| `node_type` | `adapter` for hardware or external interfaces, `operator` for internal algorithms and `other` for benchmarks and similar components |
| `repository` | Distribution repository. New repositories use `adapter-*`, `operator-*` or `other-*` respectively. Subsequent versions use the bound repository |
| `github_url` | Source repository root in the form `https://github.com/<owner>/<repository>`. Record the exact commit in the build notes |
| `artifact_id` | Unique ID assigned to this artifact |
| `platform` and `arch` | Tested OS and architecture, for example `linux` and `x86_64` |
| `artifact_type` and `entrypoint` | Type and executable name matching the archive layout |

Create a draft, upload and attach the complete `tar.gz`, compare the displayed SHA-256 against the local digest and submit for technical validation. Document how to obtain the first valid output, supply dependencies and stop the Node. Once review and publication complete, use the registered artifact metadata in the Skill lock.

**Naming example.** The source can live in [sxshco/operator-openpi-runner](https://github.com/sxshco/operator-openpi-runner), the distribution repository in [PhyAgentOS/operator-openpi-runner](https://github.com/PhyAgentOS/operator-openpi-runner) and the executable inside the archive can be `openpi_infer`. Check each name in its own context.

## 2. Prepare the Skill and evidence

1. Pin `name`, `version`, profiles and Node locks in `skill.yaml`. Use `resolver: registry` for registered dependencies. Copy each artifact ID and full archive digest from the registered entry.
2. Build with the official script. Place `skill.yaml`, `SKILL.md`, `archive-manifest.json` and runtime directories at the archive root. The inventory covers every other regular file. Keep forms, upload receipts, video and test records outside the archive.
3. Install that exact archive on a compatible host and perform [validation](09-validation.md). Record a video showing input, execution and successful outcome. Keep credentials, account information and sensitive data out of the recording.
4. The administrator selects Skill and enters the name and version from the manifest. Describe the task, inputs and outputs. Optional tags include `atomic`, `long_horizon`, `simulation` and `real_robot`. Use actual profile IDs as `profile_labels` keys. A display name is optional.
5. Attach the archive to the draft. Bind the successful run video to its SHA-256 and enter the tested profile, Core version, environment, goal and observed outcome. Submit for technical validation.

**Evidence example.** “On the cpu profile, offsets of 3 m and 4 m in the same frame returned 5.0 m, matching the reference calculation.” For benchmarks record the sample count, execution state and source of metrics.

## 3. Track review

| State or outcome | Meaning | Next step |
| --- | --- | --- |
| `draft` | Submission created | Save the ID and revision and attach materials |
| `validating` | Integrity, structure and evidence checks in progress | Inspect validation results and identify affected files |
| `pending_review` | The current revision awaits runtime review | Preserve the exact archive, prerequisites and reproduction steps |
| `environment_unsupported` | Test environment differs from declared requirements | Compare platform, device, driver and host dependencies, then retest on a matching host |
| `fail` | Review reproduced a problem | Correct the deliverable and instructions and submit a new revision |
| `pass` | Runtime review passed | Track approval and publication |
| `published` | Formal release available | Search the catalog, download and reinstall |

Technical checks cover files and declarations. Runtime review verifies behavior and task outcomes. Validate the latest revision after changes to the archive or metadata. Rerun a replaced Skill archive and bind its own video.

## 4. Confirm public delivery

Find the published version, download the archive and check SHA-256 and size. Use an independent environment to install from the Registry, verify each Node, start the target profile, reproduce a task and stop the Skill. Enter the results in the [validation record](templates/release-record.md).

Preserve the contents of published versions. When upgrading a Node, register the new artifact first, then release a new Skill version with its updated lock. Keep the previous archive and locks for recovery.
