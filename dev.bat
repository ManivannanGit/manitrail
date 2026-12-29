@echo off
REM RupeeTrail for developers: the API with auto-reload plus Vite's live screens
cd /d "%~dp0"
REM Development always uses a throwaway data folder, never the real one
set "RUPEETRAIL_DATA_DIR=%TEMP%\rupeetrail-dev-data"
where py >nul 2>&1
if %errorlevel%==0 (
    py -3 start.py --dev
) else (
    python start.py --dev
)
if errorlevel 1 pause
