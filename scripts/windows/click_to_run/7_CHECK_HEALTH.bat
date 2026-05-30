@echo off
REM ChemX V9 - Health check: hits the local Streamlit /_stcore/health endpoint
REM and (if -CheckPublicUrl) the public HTTPS URL through the reverse proxy.

setlocal
cd /d "%~dp0..\..\..\"

echo.
echo ============================================================
echo  ChemX V9 - HEALTH CHECK
echo ============================================================
echo.

powershell.exe -NoProfile -ExecutionPolicy Bypass -File "scripts\windows\health_check.ps1" -CheckPublicUrl

echo.
pause
endlocal
