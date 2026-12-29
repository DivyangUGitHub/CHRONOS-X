#!/usr/bin/env bash
# Lint, types and tests for backend and frontend. Browser tests need scripts/start running.
set -euo pipefail
cd "$(dirname "$0")/.."
PY=.venv/bin; [ -d "$PY" ] || PY=.venv/Scripts
"$PY/ruff" check src tests
"$PY/ruff" format --check src tests
"$PY/mypy"
"$PY/pytest" -q -n "${TEST_WORKERS:-2}" --dist loadfile
cd apps/web
npm run lint && npm run typecheck && npm run format && npm test && npm run build
[ "${1:-}" = "--e2e" ] && npx playwright test
echo "all checks passed"
