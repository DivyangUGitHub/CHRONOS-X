# Starts PostgreSQL (compose), the API (serving the built client) and one worker. Prints real URLs.
param([string]$Profile = "smoke", [int]$Port = 8000)
$ErrorActionPreference = "Stop"
$root = Split-Path $PSScriptRoot -Parent
Set-Location $root
New-Item -ItemType Directory -Force data | Out-Null
docker compose up -d --wait postgres; if ($LASTEXITCODE) { exit $LASTEXITCODE }
if (-not (Test-Path apps\web\dist\index.html)) { Push-Location apps\web; npm run build; Pop-Location }
foreach ($svc in @(@{n = "api"; a = @("api", "--port", "$Port") }, @{n = "worker"; a = @("worker") })) {
  $pidFile = "data\$($svc.n).pid"
  if ((Test-Path $pidFile) -and (Get-Process -Id (Get-Content $pidFile) -ErrorAction SilentlyContinue)) { continue }
  $p = Start-Process -FilePath ".venv\Scripts\chronos.exe" -ArgumentList $svc.a -PassThru -WindowStyle Hidden `
    -RedirectStandardOutput "data\$($svc.n).log" -RedirectStandardError "data\$($svc.n).err.log"
  Set-Content $pidFile $p.Id
}
$ready = $false
foreach ($i in 1..60) {
  try { Invoke-RestMethod "http://127.0.0.1:$Port/ready" | Out-Null; $ready = $true; break } catch { Start-Sleep 1 }
}
if (-not $ready) { Write-Host "the API did not become ready; see data\api.err.log"; exit 1 }
Write-Host "CHRONOS X ($Profile) ready: http://127.0.0.1:$Port  (API docs: http://127.0.0.1:$Port/api/docs)"
