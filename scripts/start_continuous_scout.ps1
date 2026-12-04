$ErrorActionPreference = 'Stop'
$scoutRoot = Split-Path -Parent $PSScriptRoot
$scoutOutput = Join-Path $scoutRoot 'output'
New-Item -ItemType Directory -Path $scoutOutput -Force | Out-Null
$scoutPython = (Get-Command python).Source
$scoutPidFile = Join-Path $scoutOutput 'continuous-scout.pid'
if (Test-Path -LiteralPath $scoutPidFile) {
    $scoutExistingId = Get-Content -LiteralPath $scoutPidFile -Raw
    $scoutHealthFile = Join-Path $scoutRoot 'config/scout_health.json'
    $scoutRecent = $false
    if (Test-Path -LiteralPath $scoutHealthFile) {
        $scoutHealth = Get-Content -LiteralPath $scoutHealthFile -Raw | ConvertFrom-Json
        $scoutAge = [datetimeoffset]::UtcNow - [datetimeoffset]::Parse($scoutHealth.heartbeat_at)
        $scoutRecent = $scoutHealth.status -eq 'running' -and $scoutHealth.pid -eq $scoutExistingId -and $scoutAge.TotalSeconds -lt 90
    }
    if ($scoutRecent -and $scoutExistingId -match '^\d+$' -and (Get-Process -Id ([int]$scoutExistingId) -ErrorAction SilentlyContinue)) {
        Write-Output "Scout process $scoutExistingId is already running."
        exit 0
    }
}
# This worker only discovers and exports. It does not stage or submit applications.
# Alerts stay disabled; publication follows the saved settings and DRY_RUN flag.
$scoutProcess = Start-Process -FilePath $scoutPython -ArgumentList @('-u','scripts/continuous_scout.py','--no-alerts','--publish') -WorkingDirectory $scoutRoot -WindowStyle Hidden -RedirectStandardOutput (Join-Path $scoutOutput 'continuous-scout.log') -RedirectStandardError (Join-Path $scoutOutput 'continuous-scout-errors.log') -PassThru
Set-Content -LiteralPath $scoutPidFile -Value $scoutProcess.Id -NoNewline
Write-Output "Started scout process $($scoutProcess.Id). See output/continuous-scout.log and config/scout_health.json."
