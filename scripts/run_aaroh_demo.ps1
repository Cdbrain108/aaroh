$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot\..
Write-Host "Starting Aaroh synthetic demo on http://127.0.0.1:8090 ..."
python -m aaroh.app --demo
