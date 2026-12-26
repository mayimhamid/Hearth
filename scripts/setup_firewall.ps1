<#
.SYNOPSIS
  Allows Hearth through Windows Firewall, for devices on the local subnet only.
.DESCRIPTION
  Creates three inbound rules. They apply to private and domain networks and to the local subnet, so
  nothing is opened to the internet. Run it once on every PC. Administrator rights are required.
.PARAMETER Remove
  Delete the rules again.
.PARAMETER WhatIf
  Show what would be done without changing anything. Works without administrator rights.
#>
param(
    [switch]$Remove,
    [switch]$WhatIf,
    [int]$HttpPort = 8765,
    [int]$DiscoveryPort = 8766,
    [int]$GamePort = 27015
)
$ErrorActionPreference = 'Stop'

$rules = @(
    @{ Name = 'Hearth (TCP)';       Protocol = 'TCP'; Ports = "$HttpPort-$($HttpPort + 5)";  Purpose = 'app connections and file transfer' }
    @{ Name = 'Hearth (Discovery)'; Protocol = 'UDP'; Ports = "$DiscoveryPort";              Purpose = 'finding other PCs' }
    @{ Name = 'Hearth (CS2)';       Protocol = 'UDP'; Ports = "$GamePort-$($GamePort + 15)"; Purpose = 'the CS2 game server' }
)

$isAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole(
    [Security.Principal.WindowsBuiltInRole]::Administrator)
if (-not $isAdmin -and -not $WhatIf) {
    Write-Host 'Administrator rights are needed. Run setup_firewall.bat, or start PowerShell as administrator.' -ForegroundColor Red
    exit 1
}

# Naming the program as well keeps Windows from showing its own prompt, which blocks the app when dismissed.
$root = Split-Path $PSScriptRoot -Parent
$packaged = Join-Path $root 'Hearth.exe'
$config = Join-Path $root '.venv\pyvenv.cfg'
$pythonHome = if (Test-Path $config) { (Select-String -Path $config -Pattern '^home\s*=\s*(.+)$').Matches[0].Groups[1].Value.Trim() }
$apps = @(@($packaged) + @(if ($pythonHome) { "$pythonHome\pythonw.exe"; "$pythonHome\python.exe" }) | Where-Object { Test-Path $_ })

foreach ($rule in $rules) {
    if ($WhatIf) {
        $verb = if ($Remove) { 'Remove' } else { 'Allow inbound' }
        Write-Host "$verb  $($rule.Name): $($rule.Protocol) $($rule.Ports), local subnet only, for $($rule.Purpose)"
        if ($rule.Name -notlike '*CS2*') { $apps | ForEach-Object { Write-Host "    also by name: $_" } }
        continue
    }
    Get-NetFirewallRule -DisplayName $rule.Name -ErrorAction SilentlyContinue | Remove-NetFirewallRule
    if (-not $Remove) {
        New-NetFirewallRule -DisplayName $rule.Name -Description "Used for $($rule.Purpose)." -Direction Inbound -Action Allow `
            -Protocol $rule.Protocol -LocalPort $rule.Ports -RemoteAddress LocalSubnet -Profile Private, Domain | Out-Null
        if ($rule.Name -notlike '*CS2*') {
            foreach ($app in $apps) {
                New-NetFirewallRule -DisplayName $rule.Name -Direction Inbound -Action Allow -Program $app -Protocol $rule.Protocol `
                    -LocalPort $rule.Ports -RemoteAddress LocalSubnet -Profile Private, Domain | Out-Null
            }
        }
        Write-Host "Allowed $($rule.Name): $($rule.Protocol) $($rule.Ports)" -ForegroundColor Green
    } else {
        Write-Host "Removed $($rule.Name)"
    }
}
if ($Remove) { exit 0 }

# A block rule always wins over an allow rule. Windows creates one when its own prompt is dismissed.
$programs = @('Hearth.exe', 'cs2.exe')
$blocked = Get-NetFirewallRule -Direction Inbound -Action Block -Enabled True -ErrorAction SilentlyContinue | ForEach-Object {
    $program = ($_ | Get-NetFirewallApplicationFilter).Program
    if ($program -and $program -ne 'Any') {
        $expanded = [Environment]::ExpandEnvironmentVariables($program)
        if ($programs -contains (Split-Path $expanded -Leaf) -or ($pythonHome -and (Split-Path $expanded -Parent) -eq $pythonHome)) {
            [pscustomobject]@{ Rule = $_.DisplayName; Program = $expanded }
        }
    }
}
if ($blocked) {
    Write-Host ''
    Write-Host 'Warning: these existing rules block the application and win over the rules above:' -ForegroundColor Yellow
    $blocked | Sort-Object Program -Unique | Format-List | Out-Host
    Write-Host 'To fix it, open "Windows Defender Firewall with Advanced Security" (wf.msc), choose Inbound Rules,'
    Write-Host 'and delete or disable the entries for these programs that show a red block symbol.'
}

$public = Get-NetConnectionProfile -ErrorAction SilentlyContinue | Where-Object NetworkCategory -eq 'Public'
if ($public) {
    Write-Host ''
    Write-Host "Note: Windows treats these networks as public, where the rules above do not apply: $($public.Name -join ', ')" -ForegroundColor Yellow
    Write-Host 'If one of them is your home network, change it to Private in Settings > Network & internet.'
}

if ($isAdmin -and ($blocked -or $public)) { Read-Host 'Press Enter to continue' | Out-Null }
