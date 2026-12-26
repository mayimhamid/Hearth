<#
.SYNOPSIS
  Runs the automated tests. Independent parts run at the same time to save time.
.PARAMETER RealCS2
  Also start the real CS2 dedicated server installed on this PC. Needs about 2 GB of free memory.
#>
param([switch]$RealCS2)
$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot -Parent
$python = Join-Path $root '.venv\Scripts\python.exe'
if (-not (Test-Path $python)) { throw 'Run scripts\install.ps1 first.' }

$parts = [ordered]@{
    'unit'                 = @('tests/unit')
    'integration-sessions' = @('tests/integration/test_two_hubs.py', '-k', 'session or member or lost_host or wrong_password or crashed_server')
    'integration-files'    = @('tests/integration/test_two_hubs.py', '-k', 'not (session or member or lost_host or wrong_password or crashed_server)')
}
$jobs = foreach ($name in $parts.Keys) {
    Start-Job -Name $name -ArgumentList $root, $python, $parts[$name] -ScriptBlock {
        param($root, $python, $arguments)
        Set-Location $root
        & $python -m pytest -q -p no:cacheprovider @arguments
        "exit code: $LASTEXITCODE"
    }
}
$failed = $false
foreach ($job in $jobs) {
    $output = Receive-Job $job -Wait
    Write-Host "=== $($job.Name)" -ForegroundColor Cyan
    $output | Select-Object -Last 30 | Out-Host
    if ($output[-1] -ne 'exit code: 0') { $failed = $true }
    Remove-Job $job
}
if ($RealCS2) {
    Write-Host '=== real CS2 dedicated server' -ForegroundColor Cyan
    & $python -m pytest -q -p no:cacheprovider --real-cs2 tests/integration/test_real_cs2.py
    if ($LASTEXITCODE -ne 0) { $failed = $true }
}
if ($failed) { Write-Host 'Some tests failed.' -ForegroundColor Red; exit 1 }
Write-Host 'All tests passed.' -ForegroundColor Green
