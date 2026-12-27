#!/usr/bin/env bash
#
# PhyAgentOS Forge/Skill CLI container helper.
#
# Quick start:
#   ./scripts/install.sh            # build image
#   ./scripts/install.sh skill list # run a paos skill command
#   ./scripts/install.sh shell      # interactive shell in the image
#
set -euo pipefail

IMAGE="${PAOS_IMAGE:-phyagentos:latest}"
DATA_DIR="${PAOS_DATA_DIR:-$HOME/.PhyAgentOS}"

_ok()   { printf "\033[32m\u2713\033[0m %s\n" "$1"; }
_err()  { printf "\033[31m\u2717\033[0m %s\n" "$1"; }
_info() { printf "\033[36m\u2192\033[0m %s\n" "$1"; }

require_docker() {
    if ! command -v docker >/dev/null 2>&1; then
        _err "Docker not found. Install: https://docs.docker.com/get-docker"
        exit 1
    fi
    if ! docker info >/dev/null 2>&1; then
        _err "Docker daemon is not running. Start Docker Desktop or the docker service."
        exit 1
    fi
}

ensure_data() {
    mkdir -p "$DATA_DIR"
}

build() {
    require_docker
    _info "Building image $IMAGE ..."
    local ctx
    ctx="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
    docker build -t "$IMAGE" "$ctx"
    _ok "Image ready: $IMAGE"
}

run_paos() {
    require_docker
    ensure_data
    docker run --rm -i \
        -v "$DATA_DIR:/root/.PhyAgentOS" \
        "$IMAGE" "$@"
}

shell() {
    require_docker
    ensure_data
    docker run --rm -it \
        -v "$DATA_DIR:/root/.PhyAgentOS" \
        --entrypoint bash \
        "$IMAGE"
}

usage() {
    cat <<EOF
PhyAgentOS Forge/Skill CLI container helper.

Usage: $0 <command> [args...]

Commands:
  (none) | install   Build the Docker image
  build              Build the Docker image only
  skill <args...>    Run a paos skill command, e.g. skill list
  forge-node <args...> Run a paos forge-node command
  shell              Open an interactive shell in the image
  help               Show this help

Environment:
  PAOS_IMAGE         Image tag                (default: phyagentos:latest)
  PAOS_DATA_DIR      Config & workspace dir   (default: ~/.PhyAgentOS)
EOF
}

main() {
    case "${1:-install}" in
        install)        build ;;
        build)          build ;;
        skill|forge-node)
            sub="$1"
            shift
            run_paos "$sub" "$@" ;;
        shell)          shell ;;
        help|-h|--help) usage ;;
        *) _err "Unknown command: $1"; echo; usage; exit 1 ;;
    esac
}

main "$@"
