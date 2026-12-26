<#
.SYNOPSIS
  Prepares Hearth to run from source. Installs Python if it is missing, creates .venv and installs packages.
  Safe to run again: it only does what is missing or changed.
.PARAMETER Dev
  Also install the test and packaging tools.
#>
param([switch]$Dev)
$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot -Parent
$venv = Join-Path $root '.venv'
$python = Join-Path $venv 'Scripts\python.exe'
$check = 'import sys; print(sys.version_info >= (3, 12) and sys.maxsize > 2**32)'

function Test-Python([string[]]$Command) {
    # The python.exe from the Microsoft Store alias exists but does nothing, so it has to answer.
    try {
        $rest = @($Command | Select-Object -Skip 1)
        return (& $Command[0] @rest -c $check 2>$null) -eq 'True'
    } catch { return $false }
}

function Find-Python {
    $candidates = @(
        @('py', '-3.13'), @('py', '-3.12'), @('py', '-3.14'), @('python'),
        @("$env:LOCALAPPDATA\Programs\Python\Python313\python.exe"), @("$env:ProgramFiles\Python313\python.exe")
    )
    foreach ($candidate in $candidates) {
        if ((Get-Command $candidate[0] -ErrorAction SilentlyContinue) -and (Test-Python $candidate)) { return $candidate }
    }
}

if (-not (Test-Path $python) -or -not (Test-Python @($python))) {
    $found = @(Find-Python)
    if (-not $found) {
        if (-not (Get-Command winget -ErrorAction SilentlyContinue)) {
            throw 'Python 3.12 or newer is missing and winget is not available. Install Python from https://www.python.org/downloads/windows/ and start again.'
        }
        Write-Host 'Python is missing. Installing Python 3.13 for this user (about 30 MB)...' -ForegroundColor Cyan
        winget install --id Python.Python.3.13 --exact --source winget --scope user --silent --accept-package-agreements --accept-source-agreements | Out-Host
        $found = @(Find-Python)
        if (-not $found) { throw 'Python could not be installed. Install it from https://www.python.org/downloads/windows/ and start again.' }
    }
    Write-Host "Creating the virtual environment with $($found -join ' ')"
    $rest = @($found | Select-Object -Skip 1)
    & $found[0] @rest -m venv --clear $venv
    if ($LASTEXITCODE -ne 0) { throw 'The virtual environment could not be created.' }
}

$name = if ($Dev) { 'requirements-dev.txt' } else { 'requirements.txt' }
$stamp = Join-Path $venv "installed-$name"
$wanted = (Get-FileHash (Join-Path $root 'requirements.txt')).Hash + (Get-FileHash (Join-Path $root $name)).Hash
if ((Test-Path $stamp) -and (Get-Content $stamp -Raw).Trim() -eq $wanted) { return }

Write-Host "Installing packages. This needs internet and takes about a minute..." -ForegroundColor Cyan
& $python -m pip install --disable-pip-version-check --quiet -r (Join-Path $root $name)
if ($LASTEXITCODE -ne 0) { throw 'Installing the packages failed. Check the internet connection and start again.' }
Set-Content $stamp $wanted
Write-Host 'Ready.' -ForegroundColor Green
