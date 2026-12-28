#!/usr/bin/env bash
# Repeatable: creates .env once, syncs locked deps, starts PostgreSQL only, applies migrations.
set -euo pipefail
cd "$(dirname "$0")/.."
[ -x .tools/Scripts/uv ] || [ -x .tools/bin/uv ] || { python -m venv .tools && .tools/*/python -m pip install -q uv; }
UV=.tools/bin/uv; [ -x "$UV" ] || UV=.tools/Scripts/uv
UV_PROJECT_ENVIRONMENT=.venv "$UV" sync --frozen --python 3.12
.venv/*/chronos init-env
docker compose up -d --wait postgres
.venv/*/alembic upgrade head
.venv/*/chronos db-roles
(cd apps/web && npm ci --no-audit --no-fund)
echo "setup complete"
