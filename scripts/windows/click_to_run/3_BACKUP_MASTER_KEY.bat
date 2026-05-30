@echo off
REM ChemX V9 - Step 3: Back up the Fernet master key to a folder you choose.
REM CRITICAL: do this BEFORE you let users sign in. Losing master.key means
REM every TOTP secret in the database becomes unrecoverable.

setlocal
cd /d "%~dp0..\..\..\"

echo.
echo ============================================================
echo  ChemX V9 - Step 3 of 6: BACK UP MASTER KEY
echo ============================================================
echo.

powershell.exe -NoProfile -ExecutionPolicy Bypass -File "scripts\windows\backup_master_key.ps1"

echo.
pause
endlocal
