# Runs scripts/security.sh through Git Bash, which every Git for Windows installation includes.
Set-Location (Split-Path $PSScriptRoot -Parent)
$git = Split-Path (Split-Path (Get-Command git).Source -Parent) -Parent
& "$git\bin\bash.exe" scripts/security.sh
exit $LASTEXITCODE
