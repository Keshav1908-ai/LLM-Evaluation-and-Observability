# Start LLMInsight locally without Docker: FastAPI on :8000 (SQLite, in-process jobs) and Next.js on :3000.
# First run creates backend\.venv, installs dependencies and seeds the synthetic demo workspace.
#   .\scripts\dev.ps1            # start both (each in its own window)
#   .\scripts\dev.ps1 -Reseed    # rebuild the demo data first
param([switch]$Reseed)
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
$Backend = Join-Path $Root "backend"
$Frontend = Join-Path $Root "frontend"
$Py = Join-Path $Backend ".venv\Scripts\python.exe"

Push-Location $Backend
try {
  if (-not (Test-Path $Py)) {
    Write-Host "> creating backend\.venv"
    python -m venv .venv
    & $Py -m pip install -q --upgrade pip
    & $Py -m pip install -q -e ".[dev]" -e "..\llminsight-sdk[dev]"
    if (-not (Test-Path ".env")) { Copy-Item ".env.example" ".env" }
    & $Py -m app.seed
  } elseif ($Reseed) {
    & $Py -m app.seed --reset
  }
} finally { Pop-Location }

if (-not (Test-Path (Join-Path $Frontend "node_modules"))) {
  Push-Location $Frontend; try { npm install } finally { Pop-Location }
}

# The path may contain characters such as '&' that break .cmd shims, so run tools through node/python directly.
Start-Process -WorkingDirectory $Backend -FilePath $Py -ArgumentList "-m uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload --reload-dir app"
Start-Process -WorkingDirectory $Frontend -FilePath "node" -ArgumentList "node_modules/next/dist/bin/next dev -p 3000"
Write-Host "> API  http://127.0.0.1:8000/docs"
Write-Host "> Web  http://127.0.0.1:3000   (demo: demo@llminsight.dev / Demo-Password-2026!)"
