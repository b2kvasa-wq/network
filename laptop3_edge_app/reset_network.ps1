# Run in PowerShell as Administrator after the demo to restore normal DHCP Wi-Fi
Set-Location $PSScriptRoot
$brainIp = "192.168.1.10"
if (Test-Path "config.env") {
    Get-Content "config.env" | ForEach-Object {
        if ($_ -match "^\s*BRAIN_IP\s*=\s*(.+?)\s*$") { $brainIp = $matches[1] }
    }
}
$wifi = Get-NetAdapter | Where-Object { $_.Status -eq "Up" -and $_.InterfaceDescription -match "Wi-Fi|Wireless|WLAN|802\.11" } | Select-Object -First 1
if (-not $wifi) {
    $wifi = Get-NetAdapter | Where-Object { $_.Status -eq "Up" -and $_.Name -notmatch "Loopback|vEthernet|Bluetooth" } | Select-Object -First 1
}
if ($wifi) {
    $ifName = $wifi.Name
    netsh interface ip set address name="$ifName" dhcp
    netsh interface ip set dns name="$ifName" dhcp
    Write-Host "Restored DHCP on $ifName." -ForegroundColor Green
}
route delete $brainIp 2>$null | Out-Null
Write-Host "Removed static host route ($brainIp)." -ForegroundColor Green
