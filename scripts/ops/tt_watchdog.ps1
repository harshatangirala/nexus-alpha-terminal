# Tangirala Terminal gateway watchdog. Task Scheduler runs it every 5 minutes (hidden, via run_hidden.vbs).
# - Nothing listening on 127.0.0.1:8730  -> start the gateway (detached, output appended to data\logs\tt_server.log).
# - Port held but /api/v1/health silent  -> count it; after 3 checks in a row (~15 min) restart it, but only if the
#   process holding the port is our gateway (python ... -m nexus.main). Anything else is logged and left alone.
# Log: data\logs\watchdog.log. Remove with scripts\ops\uninstall_tasks.ps1.
$ErrorActionPreference = 'Continue'
$root = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
$logs = Join-Path $root 'data\logs'
$log = Join-Path $logs 'watchdog.log'
$failFile = Join-Path $logs 'watchdog_fail.txt'
$uv = Join-Path $env:USERPROFILE '.local\bin\uv.exe'

function Write-Log([string]$m) { Add-Content -Path $log -Value ('{0:yyyy-MM-dd HH:mm:ss} {1}' -f (Get-Date), $m) }

function Test-Gateway {
    try {
        $r = Invoke-WebRequest -UseBasicParsing 'http://127.0.0.1:8730/api/v1/health' -TimeoutSec 15
        return ($r.StatusCode -eq 200)
    } catch { return $false }
}

function Start-Gateway {
    $api = Join-Path $root 'services\api'
    $out = Join-Path $logs 'tt_server.log'
    $cmd = '/s /c ""' + $uv + '" run python -m nexus.main >> "' + $out + '" 2>&1"'
    Start-Process -FilePath 'cmd.exe' -ArgumentList $cmd -WorkingDirectory $api -WindowStyle Hidden
    Write-Log 'started the gateway'
}

if (Test-Gateway) {
    if (Test-Path $failFile) { Remove-Item $failFile -Force }
    exit 0
}
$conn = Get-NetTCPConnection -LocalPort 8730 -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1
if (-not $conn) {
    Start-Gateway
    exit 0
}
$fails = 1
if (Test-Path $failFile) { $fails = [int](Get-Content $failFile) + 1 }
Set-Content -Path $failFile -Value $fails
Write-Log "port 8730 held by PID $($conn.OwningProcess) but /health did not answer ($fails in a row)"
if ($fails -ge 3) {
    $p = Get-CimInstance Win32_Process -Filter "ProcessId=$($conn.OwningProcess)"
    if ($p -and $p.CommandLine -match 'nexus\.main') {
        Stop-Process -Id $conn.OwningProcess -Force
        Write-Log "stopped the unresponsive gateway (PID $($conn.OwningProcess))"
        Start-Sleep -Seconds 5
        Remove-Item $failFile -Force
        Start-Gateway
    } else {
        Write-Log "PID $($conn.OwningProcess) is not the gateway; not touching it: $($p.CommandLine)"
    }
}
