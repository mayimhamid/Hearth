<#
.SYNOPSIS
  Installs or updates a separate CS2 dedicated server with SteamCMD.
.DESCRIPTION
  Not needed when CS2 is already installed through Steam on this PC, because the game contains the
  server. SteamCMD itself is not downloaded here: get it from Valve's page and extract it first.
  Needs internet access and roughly 70 GB of free space.
#>
param(
    [string]$SteamCmd = 'C:\steamcmd\steamcmd.exe',
    [string]$InstallDir = 'C:\cs2-ds'
)
$ErrorActionPreference = 'Stop'
if (-not (Test-Path $SteamCmd)) {
    Write-Host "SteamCMD was not found at $SteamCmd" -ForegroundColor Red
    Write-Host 'Download SteamCMD for Windows from https://developer.valvesoftware.com/wiki/SteamCMD, extract steamcmd.exe to'
    Write-Host 'C:\steamcmd and run this script again. Use -SteamCmd for a different path.'
    exit 1
}
$drive = Get-PSDrive -Name (Split-Path $InstallDir -Qualifier).TrimEnd(':')
$free = [math]::Round($drive.Free / 1GB)
$installed = Test-Path (Join-Path $InstallDir 'game\bin\win64\cs2.exe')
if (-not $installed -and $free -lt 75) { throw "Only $free GB are free on drive $($drive.Name):. About 75 GB are needed." }

& $SteamCmd +force_install_dir $InstallDir +login anonymous +app_update 730 validate +quit
if (-not (Test-Path (Join-Path $InstallDir 'game\bin\win64\cs2.exe'))) {
    throw 'SteamCMD finished, but cs2.exe is missing. Read the messages above and run the script again.'
}
Write-Host "The CS2 server is installed in $InstallDir" -ForegroundColor Green
if ($InstallDir -ne 'C:\cs2-ds') { Write-Host 'Set this folder under Settings > Counter-Strike 2 in Hearth.' }
