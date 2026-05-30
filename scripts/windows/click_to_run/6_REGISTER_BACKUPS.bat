@echo off
REM ChemX V9 - Step 6: Register a daily Scheduled Task that backs up
REM the DB, master key, logs, and output PDFs to C:\ChemXBackups.
REM Must be run AS ADMINISTRATOR.

setlocal
cd /d "%~dp0..\..\..\"

echo.
echo ============================================================
echo  ChemX V9 - Step 6 of 6: REGISTER DAILY BACKUPS
echo ============================================================
echo  Backups will run nightly at 23:30 to C:\ChemXBackups
echo  Edit register_backup_task.ps1 to change the time or path.
echo.

powershell.exe -NoProfile -ExecutionPolicy Bypass -File "scripts\windows\register_backup_task.ps1"

echo.
pause
endlocal
