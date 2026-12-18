# Registers the two Tangirala Terminal tasks for the current user (no admin rights needed):
#   TangiralaTerminal\Watchdog       every 5 minutes: keep the gateway on 127.0.0.1:8730 running
#   TangiralaTerminal\MasterAI-Morning  weekdays 07:05: refresh the long export and retrain the COLAB_NN model
# Both run only while you are logged on, also on battery, hidden. Undo: scripts\ops\uninstall_tasks.ps1
$ErrorActionPreference = 'Stop'
$ops = $PSScriptRoot
$vbs = Join-Path $ops 'run_hidden.vbs'
$user = "$env:USERDOMAIN\$env:USERNAME"
$principal = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Limited

$wd = New-ScheduledTaskAction -Execute 'wscript.exe' -Argument ('"{0}" "{1}"' -f $vbs, (Join-Path $ops 'tt_watchdog.ps1'))
$wdTrig = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) -RepetitionInterval (New-TimeSpan -Minutes 5)
$wdSet = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable `
    -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Minutes 5)
Register-ScheduledTask -TaskPath '\TangiralaTerminal\' -TaskName 'Watchdog' -Action $wd -Trigger $wdTrig -Settings $wdSet `
    -Principal $principal -Description 'Keeps the Tangirala Terminal gateway (127.0.0.1:8730) running.' -Force | Out-Null

$mj = New-ScheduledTaskAction -Execute 'wscript.exe' -Argument ('"{0}" "{1}"' -f $vbs, (Join-Path $ops 'masterai_morning.ps1'))
$mjTrig = New-ScheduledTaskTrigger -Weekly -DaysOfWeek Monday, Tuesday, Wednesday, Thursday, Friday -At '07:05'
$mjSet = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable `
    -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Hours 3)
Register-ScheduledTask -TaskPath '\TangiralaTerminal\' -TaskName 'MasterAI-Morning' -Action $mj -Trigger $mjTrig -Settings $mjSet `
    -Principal $principal -Description 'Refreshes the Master AI long export and retrains the COLAB_NN model before the open.' -Force | Out-Null

Get-ScheduledTask -TaskPath '\TangiralaTerminal\' | Select-Object TaskName, State
