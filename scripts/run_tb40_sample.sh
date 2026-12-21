#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."

if [[ -f .env ]]; then
    set -a
    source .env
    set +a
fi
: "${BOB_API_KEY:?Set BOB_API_KEY in .env or export it before running}"
export BOB_VERSION=2.1.0
export BOB_NODE_VERSION=24.19.0
export BOB_SKILLS_DIR="$PWD/skills"
export PYTHONPATH="$PWD"

exec uv run --locked harbor run \
    -d 'terminal-bench/terminal-bench@4.0.0' \
    -e docker \
    -a agents.bob_agent:BobAgent \
    -i terminal-bench/music-harmony \
    --ak enable_search=true \
    --ak mode=auto \
    --ak max_turns=160 \
    --ak max_cost=30 \
    --ak node_heap_mb=2048 \
    -k 1 -n 1 \
    --job-name bob-tb40-sample
