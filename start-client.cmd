@echo off
cd /d "%~dp0"
".venv\Scripts\python.exe" -m scripts.start_client
if errorlevel 1 (
    pause
    exit /b 1
)
