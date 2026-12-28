# Seeds SYNTHETIC demo tenants. Refuses to touch non-simulation tenants. Use -Reset to rebuild the demo.
param([string]$Profile = "smoke", [int]$Seed = 42, [switch]$Reset)
Set-Location (Split-Path $PSScriptRoot -Parent)
$a = @("seed", "--profile", $Profile, "--seed", $Seed); if ($Reset) { $a += "--reset" }
& .venv\Scripts\chronos.exe @a; exit $LASTEXITCODE
