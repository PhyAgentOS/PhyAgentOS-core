FROM node:24-bookworm-slim AS agent-build
WORKDIR /build
COPY PhyAgentOS/ PhyAgentOS/
COPY scripts/build_agent_core.sh scripts/
RUN bash scripts/build_agent_core.sh

FROM ghcr.io/astral-sh/uv:python3.12-bookworm-slim

LABEL org.opencontainers.image.title="PhyAgentOS" \
      org.opencontainers.image.version="1.2.0" \
      org.opencontainers.image.source="https://github.com/PhyAgentOS/PhyAgentOS-core"

RUN apt-get update && \
    apt-get install -y --no-install-recommends ca-certificates git && \
    rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY pyproject.toml README.md LICENSE ./
COPY PhyAgentOS/ PhyAgentOS/
COPY --from=agent-build /usr/local/bin/node /usr/local/bin/node
COPY --from=agent-build /build/PhyAgentOS/agent_core/dist/worker.mjs /build/PhyAgentOS/agent_core/dist/THIRD_PARTY_NOTICES.txt PhyAgentOS/agent_core/dist/
RUN uv pip install --system --no-cache .

# Release smoke check: verifies the installed console entry point and runtime version.
RUN paos --version

# Create the default data directory used by the CLI.
RUN mkdir -p /root/.PhyAgentOS

# Dora, concrete Skills, Nodes, and robot runtimes are installed or mounted separately.
ENTRYPOINT ["paos"]
CMD ["--help"]
