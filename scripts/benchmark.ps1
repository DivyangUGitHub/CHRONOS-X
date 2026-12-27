# Locked-protocol benchmark and drift replay. smoke takes a few minutes, local takes hours on a CPU.
param([string]$Profile = "smoke")
Set-Location (Split-Path $PSScriptRoot -Parent)
if ($Profile -eq "smoke") { $Profile = "benchmark-smoke" }
& .venv\Scripts\chronos.exe benchmark --profile $Profile; if ($LASTEXITCODE) { exit $LASTEXITCODE }
& .venv\Scripts\chronos.exe drift-replay --profile $Profile; exit $LASTEXITCODE
