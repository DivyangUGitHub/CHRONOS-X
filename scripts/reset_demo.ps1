# Rebuilds the disposable SYNTHETIC demo workspaces. Refuses to run when any real workspace exists.
& "$PSScriptRoot\seed.ps1" -Reset @args; exit $LASTEXITCODE
