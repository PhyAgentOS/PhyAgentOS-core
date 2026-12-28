# Release validation record

[English](release-record.md) | [简体中文](release-record_zh.md)

Use a separate record for each archive version and tested profile. Mark results as passed, failed, environment mismatch, pending or out of scope. Use relative paths for evidence and review it for sensitive information before sharing.

## Identity

| Field | Actual value |
| --- | --- |
| Resource type, name, version and profile | TBD |
| Source commit and build command | TBD |
| Archive filename, byte count and full SHA-256 | TBD |
| OS, architecture, CPU/GPU, driver, device and simulator versions | TBD |
| Core, Forge, Dora, interpreter and environment inventory | TBD |
| External model, robot description, calibration and dataset versions | TBD |
| Submission ID, revision, validation status and review outcome | TBD |

## Node inventory

| Lock key | Artifact ID and version | Entry point and type | Platform | Archive SHA-256 | Result |
| --- | --- | --- | --- | --- | --- |
| TBD | TBD | TBD | TBD | TBD | TBD |

## Test runs

| Check | Command or input | Expected and observed | Outcome | Evidence |
| --- | --- | --- | --- | --- |
| Archive installation and Node verification | TBD | TBD | Pending | TBD |
| Cold start, first frame and Tool readiness | TBD | TBD | Pending | TBD |
| First inference, solve or device feedback | TBD | TBD | Pending | TBD |
| Agent call and task postconditions | TBD | TBD | Pending | TBD |
| Invalid inputs, timeout and recovery | TBD | TBD | Pending | TBD |
| Stop, resource cleanup and repeated run | TBD | TBD | Pending | TBD |
| Public discovery, download, digest and reinstall | TBD | TBD | Pending | TBD |

## Skill video and task result

| Video | Bound archive SHA-256 | Profile and Core | Environment | Goal | Outcome and timestamp |
| --- | --- | --- | --- | --- | --- |
| TBD | TBD | TBD | TBD | TBD | TBD |

For benchmarks record the task catalog version, sample count, seed, budget, result file, scoring denominator and metrics. For failures include reproduction steps, expected and actual behavior, log locations and the version containing the fix.

[Back to registration and release](../10-release.md)
