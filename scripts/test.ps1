# Lint, types and tests for backend and frontend. -E2E also runs browser tests (needs scripts\start.ps1).
param([switch]$E2E)
$ErrorActionPreference = "Stop"
Set-Location (Split-Path $PSScriptRoot -Parent)
foreach ($c in @("ruff check src tests", "ruff format --check src tests", "mypy", "pytest -q -n 2 --dist loadfile")) {
  $exe, $rest = $c.Split(" ", 2); & ".venv\Scripts\$exe.exe" @($rest -split " " | Where-Object { $_ }); if ($LASTEXITCODE) { exit $LASTEXITCODE }
}
Push-Location apps\web
foreach ($s in "lint", "typecheck", "format", "test", "build") { npm run $s; if ($LASTEXITCODE) { exit $LASTEXITCODE } }
if ($E2E) { npx playwright test; if ($LASTEXITCODE) { exit $LASTEXITCODE } }
Pop-Location
Write-Host "all checks passed"
