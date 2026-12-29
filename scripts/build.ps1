<#
.SYNOPSIS
  Builds the packaged Windows application: dist\Hearth and dist\Hearth-<version>.zip
#>
param([switch]$SkipZip)
$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot -Parent
$python = Join-Path $root '.venv\Scripts\python.exe'
if (-not (Test-Path $python)) { throw 'Run scripts\install.ps1 -Dev first.' }
Push-Location $root
try {
    & $python packaging\make_icon.py
    if ($LASTEXITCODE -ne 0) { throw 'Creating the icon failed.' }
    & $python -m PyInstaller --noconfirm --log-level WARN --distpath dist --workpath build packaging\hearth.spec
    if ($LASTEXITCODE -ne 0) { throw 'PyInstaller failed.' }

    $target = Join-Path $root 'dist\Hearth'
    New-Item -ItemType Directory -Force (Join-Path $target 'scripts') | Out-Null
    Copy-Item packaging\setup_firewall.bat $target -Force
    Copy-Item scripts\setup_firewall.ps1, scripts\direct_wifi.ps1, scripts\install_cs2_server.ps1 (Join-Path $target 'scripts') -Force
    Copy-Item docs\QUICK_START.md (Join-Path $target 'README.txt') -Force

    if (-not $SkipZip) {
        $version = & $python -c 'import backend; print(backend.__version__)'
        $zip = Join-Path $root "dist\Hearth-$version.zip"
        if (Test-Path $zip) { Remove-Item $zip }
        Compress-Archive -Path $target -DestinationPath $zip
        Write-Host "Created $zip ($([math]::Round((Get-Item $zip).Length / 1MB)) MB)" -ForegroundColor Green
    }
    Write-Host "Created $target" -ForegroundColor Green
} finally { Pop-Location }
