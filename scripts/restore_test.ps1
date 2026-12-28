# Restores the newest backup into a disposable database and reproduces a forecast.
Set-Location (Split-Path $PSScriptRoot -Parent)
& .venv\Scripts\chronos.exe restore-test @args; exit $LASTEXITCODE
