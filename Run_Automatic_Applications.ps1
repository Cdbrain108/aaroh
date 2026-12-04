param([switch]$Apply, [switch]$ShowDashboard)
$ErrorActionPreference = 'Stop'
Push-Location $PSScriptRoot
$previousDryRun = $env:DRY_RUN
$scout = $null
$dashboard = $null
try {
    if (-not $Apply) {
        $env:DRY_RUN = 'true'
        python local_worker.py --auto-apply --once
        return
    }
    $env:DRY_RUN = 'false'
    $python = (Get-Command python).Source
    if ($ShowDashboard) {
        $schemaUri = 'http://127.0.0.1:8086/openapi.json'
        try { $service = Invoke-RestMethod $schemaUri -TimeoutSec 2 } catch { $service = $null }
        if (-not $service) {
            $previousScheduler = $env:DISABLE_SCHEDULER
            try {
                $env:DISABLE_SCHEDULER = 'true'
                $dashboard = Start-Process -FilePath $python -ArgumentList @('-m','uvicorn','scripts.workspace_server:app','--host','127.0.0.1','--port','8086') -WorkingDirectory $PSScriptRoot -WindowStyle Hidden -PassThru
            } finally { $env:DISABLE_SCHEDULER = $previousScheduler }
            for ($attempt = 0; $attempt -lt 25 -and -not $service; $attempt++) {
                if ($dashboard.HasExited) { break }
                Start-Sleep -Milliseconds 400
                try { $service = Invoke-RestMethod $schemaUri -TimeoutSec 1 } catch {}
            }
        }
        if ($service.info.title -ne 'Aaroh career workspace') { throw 'The private Aaroh dashboard could not start on port 8086.' }
    }
    $scout = Start-Process -FilePath $python -ArgumentList @('-u', 'scripts/continuous_scout.py', '--no-alerts', '--no-publish') -WorkingDirectory $PSScriptRoot -WindowStyle Hidden -PassThru
    Write-Host 'Aaroh uses your personal Chrome. Press Ctrl+C to stop.'
    $workerArgs = @('-u', 'local_worker.py', '--auto-apply', '--interval', '60')
    if ($ShowDashboard) { $workerArgs += '--show-dashboard' }
    & $python @workerArgs
    if ($LASTEXITCODE -ne 0) { throw 'The application worker stopped. See the message above.' }
} finally {
    if ($scout -and -not $scout.HasExited) {
        # Terminate only the discovery process tree launched by this terminal.
        & taskkill.exe /PID $scout.Id /T /F | Out-Null
    }
    if ($dashboard -and -not $dashboard.HasExited) { Stop-Process -Id $dashboard.Id }
    $env:DRY_RUN = $previousDryRun
    Pop-Location
}
