# Run in PowerShell on Laptop 1 (ASUS ROG) to test and create Desktop App shortcut
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

Write-Host "[1/3] Ensuring Python virtual environment and packages..." -ForegroundColor Cyan
if (-not (Test-Path ".venv\Scripts\pytest.exe")) {
    if (-not (Test-Path ".venv")) { python -m venv .venv }
    .\.venv\Scripts\python -m pip install --upgrade pip
    .\.venv\Scripts\pip install -r requirements.txt
}

Write-Host "[2/3] Running System 1 automated tests..." -ForegroundColor Cyan
.\.venv\Scripts\python -m pytest -v

Write-Host "[3/3] Tests passed! Creating Desktop App shortcut..." -ForegroundColor Green
$desktop = [Environment]::GetFolderPath("Desktop")
$lnkPath = Join-Path $desktop "System1_Brain_NOC_App.lnk"
$wsh = New-Object -ComObject WScript.Shell
$sc = $wsh.CreateShortcut($lnkPath)
$sc.TargetPath = Join-Path $PSScriptRoot "Start_Brain_App.bat"
$sc.WorkingDirectory = $PSScriptRoot
$sc.Description = "System 1 - Brain NOC & RAG Resolver Desktop App"
$sc.Save()

Write-Host "Created Desktop App shortcut: $lnkPath" -ForegroundColor Green
