@echo off
REM ChemX V9 - Run a backup immediately (in addition to the scheduled nightly one).
REM Useful before upgrades or maintenance.

setlocal
cd /d "%~dp0..\..\..\"

echo.
echo ============================================================
echo  ChemX V9 - AD-HOC BACKUP
echo ============================================================
echo.

powershell.exe -NoProfile -ExecutionPolicy Bypass -File "scripts\windows\backup_runtime.ps1"

echo.
pause
endlocal
