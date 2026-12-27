# Dumps PostgreSQL, artifacts and audit checkpoints to data/backups. Pass --keep N to prune.
Set-Location (Split-Path $PSScriptRoot -Parent)
& .venv\Scripts\chronos.exe backup @args; exit $LASTEXITCODE
