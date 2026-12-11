# Run in PowerShell as Administrator on HP Victus (System 3 - Edge Target)
$ErrorActionPreference = "Stop"

Write-Host "=== System 3 (Edge Target) Windows Setup ===" -ForegroundColor Cyan

$wifi = Get-NetAdapter | Where-Object { $_.Status -eq "Up" -and $_.InterfaceDescription -match "Wi-Fi|Wireless|WLAN|802\.11" } | Select-Object -First 1
if (-not $wifi) {
    $wifi = Get-NetAdapter | Where-Object { $_.Status -eq "Up" -and $_.Name -notmatch "Loopback|vEthernet|Bluetooth" } | Select-Object -First 1
}
if (-not $wifi) {
    throw "No active network adapter found. Connect to your hotspot/Wi-Fi first."
}

$ifName = $wifi.Name
Write-Host "Detected active adapter: $ifName" -ForegroundColor Green

Write-Host "[1/4] Setting static IP 192.168.1.30 on $ifName..."
netsh interface ip set address name="$ifName" static 192.168.1.30 255.255.255.0 192.168.1.1
netsh interface ip set dns name="$ifName" static 8.8.8.8

Write-Host "[2/4] Opening Windows Firewall for ICMP, TCP 9100/8080/53, UDP 53..."
New-NetFirewallRule -DisplayName "NOC Edge ICMPv4" -Protocol ICMPv4 -IcmpType 8 -Direction Inbound -Action Allow -ErrorAction SilentlyContinue | Out-Null
New-NetFirewallRule -DisplayName "NOC Edge Ports TCP" -Protocol TCP -LocalPort 9100,8080,53 -Direction Inbound -Action Allow -ErrorAction SilentlyContinue | Out-Null
New-NetFirewallRule -DisplayName "NOC Edge DNS UDP" -Protocol UDP -LocalPort 53 -Direction Inbound -Action Allow -ErrorAction SilentlyContinue | Out-Null

Write-Host "[3/4] Adding static route to Brain (192.168.1.10) via Error Controller (192.168.1.20)..."
route delete 192.168.1.10 2>$null | Out-Null
route add 192.168.1.10 mask 255.255.255.255 192.168.1.20

Write-Host "[4/4] Creating Python virtual environment and installing packages..."
Set-Location $PSScriptRoot
if (-not (Test-Path ".venv")) {
    python -m venv .venv
}
.\.venv\Scripts\python -m pip install --upgrade pip
.\.venv\Scripts\pip install -r requirements.txt

Write-Host "`nSetup complete! Run start_edge.bat (as Administrator) to launch System 3." -ForegroundColor Green
