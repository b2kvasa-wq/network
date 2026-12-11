@echo off
cd /d "%~dp0"
:: Auto-request Administrator privileges so netsh/firewall/route/port-53 work cleanly
net session >nul 2>&1
if %errorlevel% neq 0 (
    powershell -Command "Start-Process -FilePath '%~f0' -Verb RunAs"
    exit /b
)

if exist ".venv\Scripts\pythonw.exe" (
    start "" ".venv\Scripts\pythonw.exe" "%~dp0edge_desktop_app.py"
) else (
    start "" python "%~dp0edge_desktop_app.py"
)
