# Headless §2 workflow against the running API (scripts\start.ps1 first).
Set-Location (Split-Path $PSScriptRoot -Parent); & .venv\Scripts\chronos.exe demo @args; exit $LASTEXITCODE
