# Trains and registers a candidate as a durable job on the running API (scripts/start first).
param([string]$Profile = "local", [Parameter(ValueFromRemainingArguments)]$Rest)
Set-Location (Split-Path $PSScriptRoot -Parent); & .venv\Scripts\chronos.exe train --profile $Profile @Rest; exit $LASTEXITCODE
