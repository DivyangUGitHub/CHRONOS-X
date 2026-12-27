# Read-only environment check: makes no changes and prints no secrets.
Set-Location (Split-Path $PSScriptRoot -Parent)
function Check($name, [scriptblock]$cmd) { try { "{0,-16}{1}" -f $name, ((& $cmd 2>$null) | Select-Object -First 1) } catch { "{0,-16}MISSING" -f $name } }
Check python { python --version }
Check uv { .tools\Scripts\uv.exe --version }
Check node { node --version }
Check npm { npm --version }
Check git { git --version }
Check docker { docker info --format 'engine {{.ServerVersion}}, {{.NCPU}} CPU, {{.MemTotal}} bytes' }
Check compose { docker compose version --short }
Check gpu { if (Get-Command nvidia-smi -ErrorAction SilentlyContinue) { nvidia-smi --query-gpu=name --format=csv,noheader } else { "none (CPU profile)" } }
"{0,-16}{1:N1} GiB total, {2:N1} GiB free" -f "memory", ((Get-CimInstance Win32_ComputerSystem).TotalPhysicalMemory / 1GB), ((Get-CimInstance Win32_OperatingSystem).FreePhysicalMemory / 1MB)
foreach ($port in 5432, 8000, 5173) { if (Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue) { "port $port in use" } else { "port $port free" } }
if (Test-Path .env) { ".env present" } else { ".env missing: run scripts\setup.ps1" }
