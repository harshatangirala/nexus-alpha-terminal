# One-command start: build the web UI (if needed) and serve everything from the local backend.
#   powershell -ExecutionPolicy Bypass -File scripts\start.ps1            # DEMO mode (default)
#   $env:NEXUS_MODE="LIVE_READ_ONLY"; scripts\start.ps1                    # needs a local .env with fresh Dhan credentials
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Push-Location "$root\apps\web"
try {
    if (-not (Test-Path node_modules)) { npm ci --ignore-scripts }
    if (-not (Test-Path dist\index.html)) { npm run build }
} finally { Pop-Location }
Push-Location "$root\services\api"
try {
    uv sync --frozen
    Write-Host "NEXUS TERMINAL -> http://127.0.0.1:8730  (Ctrl+C to stop)"
    uv run python -m nexus.main
} finally { Pop-Location }
