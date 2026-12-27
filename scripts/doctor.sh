#!/usr/bin/env bash
# Read-only environment check: makes no changes and prints no secrets.
cd "$(dirname "$0")/.."
check() { printf '%-16s' "$1"; shift; "$@" 2>/dev/null | head -1 || echo "MISSING"; }
check python python --version
check uv sh -c 'ls .tools/*/uv* >/dev/null && .tools/*/uv --version'
check node node --version
check npm npm --version
check git git --version
check docker docker info --format 'engine {{.ServerVersion}}, {{.NCPU}} CPU, {{.MemTotal}} bytes'
check compose docker compose version --short
check gpu sh -c 'nvidia-smi --query-gpu=name --format=csv,noheader || echo "none (CPU profile)"'
for port in 5432 8000 5173; do (echo >/dev/tcp/127.0.0.1/$port) 2>/dev/null && echo "port $port in use" || echo "port $port free"; done
[ -f .env ] && echo ".env present" || echo ".env missing: run scripts/setup"
