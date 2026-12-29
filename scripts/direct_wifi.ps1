# Run by Hearth after the local user approves a single peer in the dashboard.
param(
    [ipaddress]$LocalIP, [ipaddress]$PeerIP,
    [ValidateRange(1024,65535)][int]$HttpPort, [ValidateRange(1024,65535)][int]$DiscoveryPort,
    [ValidateRange(1024,65535)][int]$FirstPort, [ValidateRange(1024,65535)][int]$LastPort,
    [int]$OwnerId, [ValidatePattern('^Hearth[a-f0-9]{32}$')][string]$Key,
    [switch]$WhatIf
)
$ErrorActionPreference = 'Stop'
$local = $LocalIP.ToString()
$peer = $PeerIP.ToString()
if ($peer -notmatch '^(10\.|172\.(1[6-9]|2[0-9]|3[01])\.|192\.168\.)' -or $peer -eq $local -or
    $LastPort -lt $FirstPort -or $LastPort - $FirstPort -gt 15) { throw 'Invalid peer or port range.' }
$route = $null
$rules = @()
if (!$WhatIf) {
    $stop = [Threading.EventWaitHandle]::OpenExisting($Key + 'Stop')
    $ready = [Threading.EventWaitHandle]::OpenExisting($Key + 'Ready')
}
try {
    $owner = Get-Process -Id $OwnerId
    $address = Get-NetIPAddress -IPAddress $local -AddressFamily IPv4 -PrefixLength 32
    $index = $address.InterfaceIndex
    $adapter = Get-NetAdapter -InterfaceIndex $index
    if (!$adapter.HardwareInterface -or $adapter.InterfaceType -ne 71) { throw 'Select physical Wi-Fi.' }
    $gateway = (Get-NetRoute -InterfaceIndex $index -DestinationPrefix '0.0.0.0/0' |
        Sort-Object RouteMetric | Select-Object -First 1).NextHop
    if (!$gateway -or $gateway -eq '0.0.0.0' -or $peer -eq $gateway) { throw 'Invalid Wi-Fi gateway.' }
    $prefix = "$peer/32"
    $existing = @(Get-NetRoute -DestinationPrefix $prefix -ErrorAction SilentlyContinue)
    if ($existing | Where-Object { $_.InterfaceIndex -ne $index -or $_.NextHop -ne $gateway }) {
        throw 'An existing host route conflicts with Wi-Fi.'
    }
    if ($WhatIf) {
        Write-Output "$prefix via $gateway on $local, TCP $HttpPort UDP $DiscoveryPort $FirstPort-$LastPort"
        return
    }
    if ($owner.HasExited -or $stop.WaitOne(0)) { return }
    if (!$existing.Count) {
        $route = New-NetRoute -DestinationPrefix $prefix -InterfaceIndex $index -NextHop $gateway -RouteMetric 1 -PolicyStore ActiveStore
    }
    $selected = Find-NetRoute -RemoteIPAddress $peer | Where-Object { $_.IPAddress -eq $local }
    if (!$selected) { throw 'Wi-Fi is not the selected route.' }
    $scope = @{ Direction='Inbound'; Action='Allow'; RemoteAddress=$peer; LocalAddress=$local; PolicyStore='ActiveStore' }
    $game = if ($FirstPort -eq $LastPort) { "$FirstPort" } else { "$FirstPort-$LastPort" }
    $rules += New-NetFirewallRule @scope -DisplayName "Hearth Direct TCP $peer" -Protocol TCP -LocalPort "$HttpPort"
    $rules += New-NetFirewallRule @scope -DisplayName "Hearth Direct UDP $peer" -Protocol UDP -LocalPort @("$DiscoveryPort", $game)
    $ready.Set() | Out-Null
    while (!$owner.HasExited -and !$stop.WaitOne(2000)) {
        if (!(Get-NetIPAddress -InterfaceIndex $index -IPAddress $local -PrefixLength 32 -ErrorAction SilentlyContinue)) { break }
    }
} catch {
    if ($WhatIf) { throw }
    $stop.Set() | Out-Null
} finally {
    foreach ($rule in $rules) { $rule | Remove-NetFirewallRule -ErrorAction SilentlyContinue }
    if ($route) { $route | Remove-NetRoute -Confirm:$false -ErrorAction SilentlyContinue }
}
