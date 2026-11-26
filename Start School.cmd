@echo off
setlocal
cd /d "%~dp0"
set "PYTHONPATH=%~dp0"
where py >nul 2>nul
if not errorlevel 1 (
    py -3 server.py --office
) else (
    python server.py --office
)
if errorlevel 1 pause
