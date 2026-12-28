#!/usr/bin/env bash
# Starts PostgreSQL (compose), the API (serving the built client) and one worker. Prints real URLs.
set -euo pipefail
cd "$(dirname "$0")/.."
PORT="${PORT:-8000}"
# Git Bash and PowerShell number processes differently, so on Windows one script keeps the PID files.
command -v taskkill >/dev/null && exec powershell -NoProfile -ExecutionPolicy Bypass -File scripts/start.ps1 -Port "$PORT"
BIN=.venv/bin/chronos; [ -x "$BIN" ] || BIN=.venv/Scripts/chronos
mkdir -p data
docker compose up -d --wait postgres
[ -f apps/web/dist/index.html ] || (cd apps/web && npm run build)
for svc in api worker; do
  if [ -f "data/$svc.pid" ] && kill -0 "$(cat "data/$svc.pid")" 2>/dev/null; then continue; fi
  if [ "$svc" = api ]; then "$BIN" api --port "$PORT" >"data/api.log" 2>&1 & else "$BIN" worker >"data/worker.log" 2>&1 & fi
  echo $! >"data/$svc.pid"
done
for _ in $(seq 1 60); do curl -sf "http://127.0.0.1:$PORT/ready" >/dev/null && ok=1 && break; sleep 1; done
[ -n "${ok:-}" ] || { echo "the API did not become ready; see data/api.log" >&2; exit 1; }
echo "CHRONOS X ready: http://127.0.0.1:$PORT  (API docs: http://127.0.0.1:$PORT/api/docs)"
