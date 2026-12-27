#!/usr/bin/env bash
# Browser tests against a disposable database, data directory and port. The demo is never touched.
# Usage: scripts/e2e.sh [playwright arguments]. KEEP=1 leaves the stack running afterwards.
set -euo pipefail
cd "$(dirname "$0")/.."
BIN=.venv/bin; [ -x "$BIN/chronos" ] || BIN=.venv/Scripts
export PORT="${PORT:-8010}" CHRONOS_DATA_DIR="$PWD/data/e2e/${PORT:-8010}"
eval "$("$BIN/python" scripts/_e2e_env.py "$PORT")"
rm -rf "$CHRONOS_DATA_DIR" && mkdir -p "$CHRONOS_DATA_DIR"
"$BIN/alembic" upgrade head >"$CHRONOS_DATA_DIR"/migrate.log 2>&1
"$BIN/chronos" db-roles && "$BIN/chronos" seed
[ -n "${NO_BUILD:-}" ] || (cd apps/web && npx vite build >/dev/null)
"$BIN/chronos" api --port "$PORT" >"$CHRONOS_DATA_DIR"/api.log 2>&1 & api=$!
"$BIN/chronos" worker >"$CHRONOS_DATA_DIR"/worker.log 2>&1 & worker=$!
[ -n "${KEEP:-}" ] || { . scripts/_stop_tree.sh; trap 'stop_tree $api; stop_tree $worker' EXIT; }
for _ in $(seq 1 40); do curl -sf "http://127.0.0.1:$PORT/ready" >/dev/null && break; sleep 0.5; done
cd apps/web && CHRONOS_BASE_URL="http://127.0.0.1:$PORT" npx playwright test --output "test-results/$PORT" "$@"
