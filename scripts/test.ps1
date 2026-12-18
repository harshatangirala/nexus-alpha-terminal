# Full verification: backend tests, web typecheck/unit tests/build, end-to-end (Edge), secret scan.
#   powershell -ExecutionPolicy Bypass -File scripts\test.ps1 [-SkipE2E]
param([switch]$SkipE2E)
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
function Step($name, [scriptblock]$cmd) {
    Write-Host "`n=== $name ===" -ForegroundColor Cyan
    & $cmd
    if ($LASTEXITCODE -ne 0) { throw "$name failed (exit $LASTEXITCODE)" }
}
Push-Location "$root\services\api"
try { Step "backend pytest" { uv run pytest } } finally { Pop-Location }
Push-Location "$root\apps\web"
try {
    Step "web typecheck" { npx tsc --noEmit -p tsconfig.json }
    Step "web unit tests" { npx vitest run }
    Step "web build" { npx vite build }
    if (-not $SkipE2E) {
        Remove-Item -Recurse -Force "$root\data\e2e" -ErrorAction SilentlyContinue
        Step "e2e (Edge)" { npx playwright test }
    }
} finally { Pop-Location }
Push-Location $root
try { Step "secret scan" { python -I scripts\secret_scan.py } } finally { Pop-Location }
Write-Host "`nALL CHECKS PASSED" -ForegroundColor Green
