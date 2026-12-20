#!/usr/bin/env bash
# Build the PAOS agent Core worker and its bundled dependency notices.
#
# This is the single build entry point. From a clean checkout it installs the
# pinned workspace dependencies from package-lock.json, then compiles the model
# package, the core package, and the standalone worker bundle.
set -euo pipefail

root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
workspace="$root/PhyAgentOS"

node_bin="${NODE:-node}"
npm_bin="${NPM:-npm}"

if ! command -v "$node_bin" >/dev/null 2>&1; then
	printf 'error: Node.js is required but was not found: %s\n' "$node_bin" >&2
	exit 1
fi

node_is_supported() {
	local version="$1"
	local major="${version%%.*}"
	local rest="${version#*.}"
	local minor="${rest%%.*}"
	[ "$major" -gt 22 ] || { [ "$major" -eq 22 ] && [ "$minor" -ge 19 ]; }
}

node_version="$("$node_bin" -p 'process.versions.node')"
if ! node_is_supported "$node_version" && [ -z "${NODE:-}" ]; then
	# Local development fallback: use the repository tool cache when the
	# Node on PATH is older than the minimum supported release.
	for candidate in "$HOME"/.cache/phyagentos-tools/node-v*-linux-x64/bin/node; do
		[ -x "$candidate" ] || continue
		candidate_version="$("$candidate" -p 'process.versions.node')"
		if node_is_supported "$candidate_version"; then
			node_bin="$candidate"
			npm_bin="$(dirname "$candidate")/npm"
			node_version="$candidate_version"
			break
		fi
	done
fi
if ! node_is_supported "$node_version"; then
	printf 'error: Node.js >= 22.19.0 is required; found %s\n' "$node_version" >&2
	exit 1
fi
if ! command -v "$npm_bin" >/dev/null 2>&1; then
	printf 'error: npm is required but was not found: %s\n' "$npm_bin" >&2
	exit 1
fi

node_bin="$(command -v "$node_bin")"

# npm lifecycle scripts must use the same Node.js we validated.
export PATH="$(dirname "$node_bin"):$PATH"

cd "$workspace"

if [ ! -d node_modules ] || [ ! -x node_modules/.bin/tsc ] || [ ! -e node_modules/@paos/agent-model ] || [ ! -e node_modules/@earendil-works/pi-coding-agent ]; then
	printf 'Installing pinned workspace dependencies with npm ci --ignore-scripts...\n'
	"$npm_bin" ci --ignore-scripts --include=dev --include=optional --no-audit --no-fund
fi

if [ ! -d agent/packages/ai/src/providers/data ]; then
	printf 'Hydrating model catalog...\n'
	"$npm_bin" run generate-models -w @earendil-works/pi-ai
fi

rm -rf agent_model/dist agent_core/dist
"$npm_bin" run build:agent-runtime
"$npm_bin" run build

printf 'Built %s\n' "$workspace/agent_core/dist/worker.mjs"
printf 'Notices %s\n' "$workspace/agent_core/dist/THIRD_PARTY_NOTICES.txt"
