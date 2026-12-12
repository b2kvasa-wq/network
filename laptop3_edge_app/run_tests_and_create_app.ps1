# Run in PowerShell on Laptop 3 (HP Victus) to test and create Desktop App shortcut
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

Write-Host "[1/3] Ensuring Python virtual environment and packages..." -ForegroundColor Cyan
if (-not (Test-Path ".venv\Scripts\pytest.exe")) {
    if (-not (Test-Path ".venv")) { python -m venv .venv }
    .\.venv\Scripts\python -m pip install --upgrade pip
    .\.venv\Scripts\pip install -r requirements.txt
}

Write-Host "[2/3] Running System 3 automated tests..." -ForegroundColor Cyan
.\.venv\Scripts\python -m pytest -v

Write-Host "[3/3] Tests passed! Creating Desktop App shortcut..." -ForegroundColor Green
$desktop = [Environment]::GetFolderPath("Desktop")
$lnkPath = Join-Path $desktop "System3_Edge_Target_App.lnk"
$wsh = New-Object -ComObject WScript.Shell
$sc = $wsh.CreateShortcut($lnkPath)
$sc.TargetPath = Join-Path $PSScriptRoot "Start_Edge_App.bat"
$sc.WorkingDirectory = $PSScriptRoot
$sc.IconLocation = "$env:SystemRoot\System32\shell32.dll,18"
$sc.Description = "System 3 - Edge Target (Tower #402) Desktop App"
$sc.Save()

Write-Host "Created Desktop App shortcut: $lnkPath" -ForegroundColor Green
