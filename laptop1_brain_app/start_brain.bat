@echo off
cd /d "%~dp0"
echo Starting System 1 (Brain NOC Controller & RAG Engine) on http://127.0.0.1:8000 ...
start "System 1 - Brain NOC Server (8000)" cmd /k ".venv\Scripts\python.exe -m uvicorn src.server:app --host 0.0.0.0 --port 8000"
timeout /t 3 /nobreak >nul
start http://127.0.0.1:8000
