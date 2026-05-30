@echo off
REM ChemX V9.1 - 9-point deep health check.
REM Verifies: process, Streamlit health, app JSON health, DB, output/ writable,
REM master key, disk space, public HTTPS, certificate expiry.
setlocal
cd /d "%~dp0..\..\..\"
echo.
echo ============================================================
echo  ChemX V9.1 - DEEP HEALTH CHECK (9 points)
echo ============================================================
echo.
powershell.exe -NoProfile -ExecutionPolicy Bypass ^
    -File "deployment\monitoring\deep_health_check.ps1"
echo.
pause
endlocal
