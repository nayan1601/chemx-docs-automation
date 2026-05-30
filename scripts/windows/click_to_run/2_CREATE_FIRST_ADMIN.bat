@echo off
REM ChemX V9 - Step 2: Create the first administrator user (interactive).
REM You'll be prompted for username, full name, and password (twice).

setlocal
cd /d "%~dp0..\..\..\"

echo.
echo ============================================================
echo  ChemX V9 - Step 2 of 6: CREATE FIRST ADMIN
echo ============================================================
echo.

powershell.exe -NoProfile -ExecutionPolicy Bypass -File "scripts\windows\create_first_admin.ps1"

echo.
pause
endlocal
