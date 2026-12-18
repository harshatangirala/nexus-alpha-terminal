# Performance checks: backend hub throughput (pytest) and the 500-symbol browser soak test (Edge).
# Needs the cached public instrument masters (scripts\fetch_instrument_masters.ps1) for 500 real symbols.
#   powershell -ExecutionPolicy Bypass -File scripts\perf.ps1
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Push-Location "$root\services\api"
try {
    uv run pytest tests/test_perf.py -s -q
    if ($LASTEXITCODE -ne 0) { throw "backend perf test failed" }
} finally { Pop-Location }
Push-Location "$root\apps\web"
try {
    npx vite build
    if ($LASTEXITCODE -ne 0) { throw "web build failed" }
    Remove-Item -Recurse -Force "$root\data\perf" -ErrorAction SilentlyContinue
    $env:NEXUS_PERF = "1"
    npx playwright test
    if ($LASTEXITCODE -ne 0) { throw "browser soak test failed" }
} finally {
    Remove-Item Env:\NEXUS_PERF -ErrorAction SilentlyContinue
    Pop-Location
}
Write-Host "`nPERF CHECKS PASSED (numbers are printed above as [perf] lines)" -ForegroundColor Green
