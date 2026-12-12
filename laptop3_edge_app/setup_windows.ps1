# Run in PowerShell as Administrator on HP Victus (System 3 - Edge Target)
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

Write-Host "=== System 3 (Edge Target) Windows Setup ===" -ForegroundColor Cyan

# Load BRAIN_IP, CONTROLLER_IP, EDGE_IP from config.env
$cfg = @{}
if (Test-Path "config.env") {
    Get-Content "config.env" | ForEach-Object {
        if ($_ -match "^\s*([^#=]+?)\s*=\s*(.+?)\s*$") {
            $cfg[$matches[1]] = $matches[2]
        }
    }
}
$brainIp = if ($cfg["BRAIN_IP"]) { $cfg["BRAIN_IP"] } else { "192.168.1.10" }
$ctrlIp  = if ($cfg["CONTROLLER_IP"]) { $cfg["CONTROLLER_IP"] } else { "192.168.1.20" }
$edgeIp  = if ($cfg["EDGE_IP"]) { $cfg["EDGE_IP"] } else { "192.168.1.30" }

$wifi = Get-NetAdapter | Where-Object { $_.Status -eq "Up" -and $_.InterfaceDescription -match "Wi-Fi|Wireless|WLAN|802\.11" } | Select-Object -First 1
if (-not $wifi) {
    $wifi = Get-NetAdapter | Where-Object { $_.Status -eq "Up" -and $_.Name -notmatch "Loopback|vEthernet|Bluetooth" } | Select-Object -First 1
}
if (-not $wifi) {
    throw "No active network adapter found. Connect to your hotspot/Wi-Fi first."
}

$ifName = $wifi.Name
$ipCfg = Get-NetIPConfiguration -InterfaceAlias $ifName -ErrorAction SilentlyContinue
$edgePrefix = ($edgeIp -replace "\.\d+$", "")
$detectedGw = if ($ipCfg -and $ipCfg.IPv4DefaultGateway) { $ipCfg.IPv4DefaultGateway.NextHop } else { "" }
if ($detectedGw -and $detectedGw.StartsWith("$edgePrefix.")) {
    $gw = $detectedGw
} else {
    $gw = "$edgePrefix.1"
    if ($detectedGw) {
        Write-Host "[WARN] Current Wi-Fi gateway ($detectedGw) != $edgePrefix.x subnet. Using $gw; connect all 3 laptops to the same $edgePrefix.x hotspot!" -ForegroundColor Yellow
    }
}

Write-Host "Adapter: $ifName | Static IP: $edgeIp | Gateway: $gw" -ForegroundColor Green

Write-Host "[1/4] Setting static IP $edgeIp..."
netsh interface ip set address name="$ifName" static $edgeIp 255.255.255.0 $gw
netsh interface ip set dns name="$ifName" static 8.8.8.8
for ($w = 0; $w -lt 16; $w++) {
    $bound = Get-NetIPAddress -InterfaceAlias $ifName -AddressFamily IPv4 -ErrorAction SilentlyContinue | Where-Object { $_.IPAddress -eq $edgeIp }
    if ($bound) { break }
    Start-Sleep -Milliseconds 500
}

Write-Host "[2/4] Opening Windows Firewall (Any profile) for ICMP, TCP 9100/8080/53, UDP 53..."
New-NetFirewallRule -DisplayName "NOC Edge ICMPv4" -Protocol ICMPv4 -IcmpType 8 -Direction Inbound -Profile Any -Action Allow -ErrorAction SilentlyContinue | Out-Null
New-NetFirewallRule -DisplayName "NOC Edge Ports TCP" -Protocol TCP -LocalPort 9100,8080,53 -Direction Inbound -Profile Any -Action Allow -ErrorAction SilentlyContinue | Out-Null
New-NetFirewallRule -DisplayName "NOC Edge DNS UDP" -Protocol UDP -LocalPort 53 -Direction Inbound -Profile Any -Action Allow -ErrorAction SilentlyContinue | Out-Null

Write-Host "[3/4] Adding static route to Brain ($brainIp) via Error Controller ($ctrlIp)..."
route delete $brainIp 2>$null | Out-Null
route add $brainIp mask 255.255.255.255 $ctrlIp metric 5
ping -n 1 -w 400 $ctrlIp 2>$null | Out-Null

Write-Host "[4/4] Checking Python virtual environment..."
if (-not (Test-Path ".venv\Scripts\uvicorn.exe")) {
    if (-not (Test-Path ".venv")) {
        python -m venv .venv
    }
    .\.venv\Scripts\python -m pip install --upgrade pip
    .\.venv\Scripts\pip install -r requirements.txt
} else {
    Write-Host ".venv already ready (skipping pip install)." -ForegroundColor DarkGray
}

Write-Host "`nSetup complete! Edge Target is ready." -ForegroundColor Green
