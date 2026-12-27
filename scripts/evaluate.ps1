# Rolling-origin backtest as a durable job on the running API (scripts/start first).
param([string]$Profile = "local", [Parameter(ValueFromRemainingArguments)]$Rest)
Set-Location (Split-Path $PSScriptRoot -Parent); & .venv\Scripts\chronos.exe evaluate --profile $Profile @Rest; exit $LASTEXITCODE
