# Master AI morning job. Task Scheduler runs it on weekdays at 07:05 IST (Dhan publishes the previous session's daily
# candles by ~07:00). It keeps the COLAB_NN signals file fresh without anyone opening Colab:
#   1. wait for the gateway (up to 15 min),
#   2. refresh the long export (every board stock since 2010, ~10 min of Dhan daily requests),
#   3. retrain notebooks\MASTER_AI_Colab.py locally (XGBoost + CNN on CPU, below-normal priority, ~40 min),
#      which writes signals\signals_latest.json on Drive; the gateway re-reads it within 10 minutes,
#   4. log the gate AUC. The agent still trades only if the gate AUC >= 0.52 and a name reaches p_up >= 0.55.
# A failure leaves the previous signals file in place (the agent ignores it once it is 4 days old).
# Log: data\logs\masterai_morning.log. Smoke test: -SkipExport -Dir <copy of the Drive folder> -MaxStocks 20 -Epochs 1
param(
    [switch]$SkipExport,
    [string]$Dir = 'G:\My Drive\antigravity_workspace\nexus_masterai',
    [int]$MaxStocks = 0,
    [int]$Epochs = 10
)
$ErrorActionPreference = 'Stop'
$root = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
$log = Join-Path $root 'data\logs\masterai_morning.log'
$uv = Join-Path $env:USERPROFILE '.local\bin\uv.exe'
$api = 'http://127.0.0.1:8730/api/v1/tt/master'

function Write-Log([string]$m) { Add-Content -Path $log -Value ('{0:yyyy-MM-dd HH:mm:ss} {1}' -f (Get-Date), $m) }
function Get-LongExport { (Invoke-RestMethod "$api/models" -TimeoutSec 30).colab.long_export }

try {
    Write-Log "=== morning job: export=$(-not $SkipExport) dir=$Dir max_stocks=$MaxStocks epochs=$Epochs"
    $deadline = (Get-Date).AddMinutes(15)
    while ($true) {
        try { Invoke-RestMethod 'http://127.0.0.1:8730/api/v1/health' -TimeoutSec 15 | Out-Null; break }
        catch {
            if ((Get-Date) -gt $deadline) { throw 'the gateway did not answer for 15 minutes' }
            Start-Sleep -Seconds 30
        }
    }
    if (-not $SkipExport) {
        $r = Invoke-RestMethod "$api/control" -Method Post -TimeoutSec 30 -ContentType 'application/json' `
            -Headers @{ 'X-Nexus-Client' = 'web' } -Body '{"action": "export_long", "body": {}}'
        if (-not $r.ok) { throw "export_long refused: $($r.error)" }
        $deadline = (Get-Date).AddMinutes(45)
        do { Start-Sleep -Seconds 30; $st = Get-LongExport } while ($st.state -eq 'running' -and (Get-Date) -lt $deadline)
        if ($st.state -ne 'done') { throw "long export ended in state '$($st.state)': $($st.last_error)" }
        Write-Log "long export done: $($st.stocks) stocks, median $($st.median_bars) sessions, $($st.errors) errors"
    }
    $env:MASTER_AI_DIR = $Dir
    $env:MASTER_AI_DATA = 'long'
    $env:MASTER_AI_GBM = 'xgboost'
    $env:MASTER_AI_EPOCHS = "$Epochs"
    $env:MASTER_AI_MAX_STOCKS = "$MaxStocks"
    $env:MASTER_AI_MIN_VALUE_CR = '5'
    $trainer = Join-Path $root 'notebooks\MASTER_AI_Colab.py'
    $t0 = Get-Date
    # start /belownormal: the trainer and its python child run below the gateway's priority.
    $inner = 'start "" /b /wait /belownormal "' + $uv + '" run --no-project -q --with numpy --with pandas --with lightgbm ' +
             '--with scikit-learn --with torch --with xgboost --with yfinance python -I "' + $trainer + '" >> "' + $log + '" 2>&1'
    # Start-Process passes the command line verbatim (PowerShell 5.1 mangles quotes in native-command arguments).
    $proc = Start-Process -FilePath 'cmd.exe' -ArgumentList ('/s /c "' + $inner + '"') -Wait -PassThru -NoNewWindow
    $code = $proc.ExitCode
    if ($code -ne 0) { throw "the trainer exited with code $code (see the lines above)" }
    $sig = Get-Content -Raw -Path (Join-Path $Dir 'signals\signals_latest.json') | ConvertFrom-Json
    if ([datetime]::Parse($sig.run_at).ToUniversalTime() -lt $t0.ToUniversalTime().AddMinutes(-1)) {
        throw 'signals_latest.json was not rewritten by this run'
    }
    $fno = @($sig.signals | Where-Object { $_.fno })
    $top = if ($fno.Count) { ($fno | Measure-Object -Property p_up -Maximum).Maximum } else { $null }
    Write-Log ("done in {0:N0} min: gate AUC {1:N4}, as of {2}, {3} signals, top F&O p_up {4}; agent trades: {5}" -f `
        ((Get-Date) - $t0).TotalMinutes, $sig.oos.auc, $sig.generated_at, @($sig.signals).Count, $top,
        ($sig.oos.auc -ge 0.52 -and $top -ge 0.55))
    exit 0
} catch {
    Write-Log "FAILED: $_"
    exit 1
}
