#!/usr/bin/env bash
# Stops only processes this project started (PID files) and its compose services; data is kept.
cd "$(dirname "$0")/.."
# Git Bash and PowerShell number processes differently, so on Windows one script keeps the PID files.
command -v taskkill >/dev/null && exec powershell -NoProfile -ExecutionPolicy Bypass -File scripts/stop.ps1
. scripts/_stop_tree.sh
for n in api worker; do
  [ -f "data/$n.pid" ] && { stop_tree "$(cat "data/$n.pid")"; rm -f "data/$n.pid"; }
done
docker compose --profile "*" stop
