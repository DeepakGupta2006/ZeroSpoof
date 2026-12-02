# One-click start for Windows (PowerShell).  Run from the ZeroSpoof folder:
#     powershell -ExecutionPolicy Bypass -File scripts\start.ps1          # normal
#     powershell -ExecutionPolicy Bypass -File scripts\start.ps1 -Demo    # webcam demo (weak pulse tolerated)
# Opens two windows (backend :8000, web :3000) and the browser. Close those windows to stop.
param([switch]$Demo)
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot

# --- backend setup (first time only) ---
Push-Location "$root\inference"
if (-not (Test-Path ".venv")) { python -m venv .venv }
& ".\.venv\Scripts\python.exe" -m pip install -q -r requirements.txt
Pop-Location

# --- web setup (first time only) ---
Push-Location "$root\web"
if (-not (Test-Path ".env.local")) { Copy-Item ".env.example" ".env.local" }
if (-not (Test-Path "node_modules")) { npm install --no-audit --no-fund }
Pop-Location

$demoLine = if ($Demo) { '$env:ZS_DEMO_RELAX="1"; ' } else { "" }
Start-Process powershell -ArgumentList "-NoExit", "-Command", "cd '$root\inference'; $demoLine.\.venv\Scripts\Activate.ps1; uvicorn zerospoof.main:app --port 8000"
Start-Process powershell -ArgumentList "-NoExit", "-Command", "cd '$root\web'; npm run dev"

Write-Host "Waiting for the servers..."
Start-Sleep -Seconds 10
Start-Process "http://localhost:3000"
Write-Host "Demo: http://localhost:3000   Dashboard: http://localhost:3000/dashboard"
Write-Host "Problems?  .\inference\.venv\Scripts\python.exe tools\doctor.py"
