# Development: backend with Vite hot reload. Opens the API in a separate window.
#   powershell -ExecutionPolicy Bypass -File scripts\dev.ps1   ->  UI at http://127.0.0.1:5173
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Start-Process powershell -ArgumentList "-NoExit", "-Command", "Set-Location '$root\services\api'; uv run python -m nexus.main"
Push-Location "$root\apps\web"
try { npm run dev } finally { Pop-Location }
