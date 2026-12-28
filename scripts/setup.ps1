# Repeatable: creates .env once, syncs locked deps, starts PostgreSQL only, applies migrations.
param([string]$Profile = "smoke")
$ErrorActionPreference = "Stop"
Set-Location (Split-Path $PSScriptRoot -Parent)
if (-not (Test-Path .tools\Scripts\uv.exe)) { python -m venv .tools; .tools\Scripts\python -m pip install -q uv }
$env:UV_PROJECT_ENVIRONMENT = ".venv"
.tools\Scripts\uv sync --frozen --python 3.12; if ($LASTEXITCODE) { exit $LASTEXITCODE }
.venv\Scripts\chronos init-env; if ($LASTEXITCODE) { exit $LASTEXITCODE }
docker compose up -d --wait postgres; if ($LASTEXITCODE) { exit $LASTEXITCODE }
.venv\Scripts\alembic upgrade head; if ($LASTEXITCODE) { exit $LASTEXITCODE }
.venv\Scripts\chronos db-roles; if ($LASTEXITCODE) { exit $LASTEXITCODE }
Push-Location apps\web; npm ci --no-audit --no-fund; Pop-Location
Write-Host "setup complete (profile $Profile)"
