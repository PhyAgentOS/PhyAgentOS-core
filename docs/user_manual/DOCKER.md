# Docker Deployment Guide

> Version: 1.2.0 · [中文](DOCKER_zh.md)

The repository ships a Docker image for the `paos` Forge/Skill CLI. Use it to install and inspect
Skills, manage Nodes, and run the same commands as a host installation.

> Image base: `ghcr.io/astral-sh/uv:python3.12-bookworm-slim` (CPU, a few hundred MB)

---

## What's in the image

| Component | Description |
|:----------|:------------|
| Python 3.12 runtime | All `pyproject.toml` dependencies installed via `uv` |
| `paos` CLI | Registered as the entrypoint |
| Config directory | `/root/.PhyAgentOS` (persisted to the host via a volume mount) |
| Default command | `paos --help` |

The image does **not** include Dora CLI, concrete Forge Skills or Nodes, GPU / CUDA, Isaac Sim,
BEHAVIOR-1K, or other robot Runtime dependencies. `paos skill start` is therefore not supported in
the stock image. Run a managed Runtime from a host-native installation following the
[user manual](../en/02-user-manual.md#dora-cli-for-managed-skill-profiles), or build a custom image
containing Dora CLI v0.4.1 with `dora-message` v0.7.0 and every prerequisite of the selected Skill
profile.

---

## Prerequisites

- **Docker 20.10+** (with the daemon running)
- Optional: **Docker Compose v2** (if you use `docker-compose.yml`)

```bash
docker --version
docker info   # confirm the daemon is up
```

---

## Build and run

The `./scripts/install.sh` commands below are run from the repository root.

```bash
# Build the image
./scripts/install.sh

# Run any Forge/Skill command
./scripts/install.sh skill list
./scripts/install.sh skill search <skill-name>
./scripts/install.sh forge-node verify <skill-name> <node-id>
```

### Full command list

| Command | Purpose |
|:--------|:--------|
| `./scripts/install.sh` | (default) build the image |
| `./scripts/install.sh build` | build the image only |
| `./scripts/install.sh skill <args...>` | run a `paos skill` command |
| `./scripts/install.sh forge-node <args...>` | run a `paos forge-node` command |
| `./scripts/install.sh shell` | open a shell in the image |
| `./scripts/install.sh help` | show help |

---

## Configuration and environment

### Data directory

Config, installed Skills, Runtime state, and lifecycle logs live on the host under
`~/.PhyAgentOS`, injected into the container via a volume mount:

```
Host ~/.PhyAgentOS  ⟷  Container /root/.PhyAgentOS
```

Removing the image does not lose data.

### Configurable environment variables

| Variable | Default | Description |
|:---------|:--------|:------------|
| `PAOS_DATA_DIR` | `~/.PhyAgentOS` | Config & data directory |
| `PAOS_IMAGE` | `phyagentos:latest` | Image tag |
| `PAOS_RESOURCE_REGISTRY_URL` | unset | Overrides `resourceRegistry.url` inside the container |

Example:

```bash
PAOS_DATA_DIR=/data/paos ./scripts/install.sh skill list
```

### Registry configuration

Set `resourceRegistry.url` in `~/.PhyAgentOS/config.json`, or pass
`PAOS_RESOURCE_REGISTRY_URL` to the container. See the
[Forge configuration reference](https://github.com/PhyAgentOS/PhyAgentOS-core/blob/main/docs/en/04-forge-configuration-reference.md).

---

## Using Docker Compose

```bash
# Show CLI help
docker compose run --rm phyagentos

# Run a Skill command
docker compose run --rm phyagentos skill list
```

---

## Using Docker directly

`docker build` must be run from the repository root:

```bash
docker build -t phyagentos:latest .

docker run --rm -v ~/.PhyAgentOS:/root/.PhyAgentOS phyagentos:latest --help
docker run --rm -v ~/.PhyAgentOS:/root/.PhyAgentOS phyagentos:latest skill list
```

---

## Known limitations

### 1. Managed Forge Skill Runtime is not included

The stock image has no Dora CLI or concrete Forge Runtime artifacts. `paos skill start` requires an
explicitly extended image containing Dora CLI v0.4.1, `dora-message` v0.7.0, and the selected
Skill's platform dependencies.

### 2. Container runs as root

To stay consistent with the `~/.PhyAgentOS:/root/.PhyAgentOS` volume-mount convention, the image
runs as root by default. For production hardening, consider adding a non-root user and a
healthcheck later.

### 3. No GPU support

This is a CPU image and does not support Isaac Sim / BEHAVIOR-1K or other CUDA-based simulation.
For GPU, switch the base image to `nvidia/cuda` and run with `--gpus all`.

---

## Troubleshooting

| Symptom | Solution |
|:--------|:---------|
| `docker: command not found` | Install Docker: <https://docs.docker.com/get-docker> |
| `Cannot connect to the Docker daemon` | Start Docker Desktop or `sudo systemctl start docker` |
| Build OOM / slow | Increase Docker memory; first build downloads deps, later builds use cache |
| Skill cannot reach the Registry | Set `PAOS_RESOURCE_REGISTRY_URL` or `resourceRegistry.url` |
| `paos skill start` reports missing Dora | Use a host-native installation or extend the image with Dora CLI |

---

## Related files

- [`Dockerfile`](../../Dockerfile) — image build definition
- [`docker-compose.yml`](../../docker-compose.yml) — Compose orchestration
- [`.dockerignore`](../../.dockerignore) — build-ignore rules
- [`scripts/install.sh`](../../scripts/install.sh) — container helper script
