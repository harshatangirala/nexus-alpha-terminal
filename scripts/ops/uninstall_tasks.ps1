# Removes the Tangirala Terminal scheduled tasks (the gateway itself keeps running until you close it).
Get-ScheduledTask -TaskPath '\TangiralaTerminal\' -ErrorAction SilentlyContinue | Unregister-ScheduledTask -Confirm:$false
Get-ScheduledTask -TaskPath '\TangiralaTerminal\' -ErrorAction SilentlyContinue
