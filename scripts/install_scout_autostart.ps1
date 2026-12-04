# Run from a normal user terminal to keep the worker running after sign-in.
$ErrorActionPreference = 'Stop'
$scoutRoot = Split-Path -Parent $PSScriptRoot
$scoutPython = (Get-Command python).Source
$scoutWorker = Join-Path $scoutRoot 'scripts/continuous_scout.py'
$scoutAction = New-ScheduledTaskAction -Execute $scoutPython -Argument ('-u "' + $scoutWorker + '" --no-alerts --publish') -WorkingDirectory $scoutRoot
$scoutTrigger = New-ScheduledTaskTrigger -AtLogOn -User ([System.Security.Principal.WindowsIdentity]::GetCurrent().Name)
$scoutSettings = New-ScheduledTaskSettingsSet -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1) -ExecutionTimeLimit ([timespan]::Zero) -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
Register-ScheduledTask -TaskName 'Aaroh Continuous Scout' -Action $scoutAction -Trigger $scoutTrigger -Settings $scoutSettings -Description 'Refresh jobs, walk-ins and hiring news using saved sources and candidate preferences.' -Force | Out-Null
Start-ScheduledTask -TaskName 'Aaroh Continuous Scout'
Write-Output 'Aaroh Continuous Scout installed for sign-in and started.'
