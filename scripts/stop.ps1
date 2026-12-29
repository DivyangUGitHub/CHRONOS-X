# Stops only processes this project started (PID files) and its compose services; data is kept.
Set-Location (Split-Path $PSScriptRoot -Parent)
foreach ($n in "api", "worker") {
  $f = "data\$n.pid"
  if (Test-Path $f) { $id = Get-Content $f
    # Check the name: Windows reuses process ids. /T also ends the interpreter the launcher started.
    if ((Get-Process -Id $id -ErrorAction SilentlyContinue).ProcessName -eq "chronos") { taskkill /T /F /PID $id | Out-Null }
    Remove-Item $f }
}
docker compose --profile "*" stop
