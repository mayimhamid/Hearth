<#
.SYNOPSIS
  Starts Hearth from source. Installs or updates whatever is missing first.
.EXAMPLE
  .\scripts\start.ps1
  .\scripts\start.ps1 --browser
#>
$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot -Parent
& (Join-Path $PSScriptRoot 'install.ps1')

# Ask for the firewall rules once. Refusing is fine: setup_firewall.bat can be run at any time.
$asked = Join-Path $root '.venv\firewall-asked'
if (-not ($args -contains '--loopback') -and -not (Test-Path $asked)) {
    netsh advfirewall firewall show rule name="Hearth (TCP)" | Out-Null
    if ($LASTEXITCODE -ne 0) {
        Write-Host 'Windows asks for permission now, so that other PCs on your network can reach this one.' -ForegroundColor Cyan
        $script = Join-Path $PSScriptRoot 'setup_firewall.ps1'
        try {
            Start-Process powershell -Verb RunAs -Wait -ArgumentList "-NoProfile -ExecutionPolicy Bypass -File `"$script`""
        } catch {
            Write-Host 'Skipped. Other PCs may not see this one until you run setup_firewall.bat.' -ForegroundColor Yellow
        }
    }
    Set-Content $asked (Get-Date -Format s)
}

$console = @($args | Where-Object { $_ -in '--headless', '--browser', '--help', '--version' }).Count -gt 0
Push-Location $root
try {
    if ($console) {
        & (Join-Path $root '.venv\Scripts\python.exe') -m backend @args
        exit $LASTEXITCODE
    }
    # pythonw has no console, so this window can close while the app keeps running.
    $quoted = @('-m', 'backend') + @($args | ForEach-Object { if ($_ -match '\s') { "`"$_`"" } else { $_ } })
    $app = Start-Process (Join-Path $root '.venv\Scripts\pythonw.exe') -ArgumentList $quoted -WorkingDirectory $root -PassThru
    if ($app.WaitForExit(4000) -and $app.ExitCode -ne 0) { throw "The app closed right away. See $env:LOCALAPPDATA\Hearth\logs\hub.log" }
} finally { Pop-Location }
