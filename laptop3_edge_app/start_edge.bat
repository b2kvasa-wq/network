@echo off
cd /d "%~dp0"
echo Starting System 3 (Edge Target) Agent on port 9100 + Telecom 8080...
start "System 3 - Edge Agent (9100)" cmd /k ".venv\Scripts\python.exe -m uvicorn edge_agent:app --host 0.0.0.0 --port 9100"
timeout /t 2 /nobreak >nul
start "System 3 - Live Cascading Monitor" cmd /k ".venv\Scripts\python.exe edge_monitor.py"
