@echo off
REM ChemX V9 - Step 1: Install Python venv + dependencies + DB + master key.
REM Double-click this file to run. Requires Python 3.11 or 3.12 installed and on PATH.
REM Run this AS ADMINISTRATOR (right-click > Run as administrator) the first time.

setlocal
cd /d "%~dp0..\..\..\"

echo.
echo ============================================================
echo  ChemX V9 - Step 1 of 6: INSTALL
echo ============================================================
echo  Repo root: %CD%
echo.

powershell.exe -NoProfile -ExecutionPolicy Bypass -File "scripts\windows\install_windows.ps1" -SkipPreflight

echo.
echo ============================================================
echo  Step 1 done. Next: 2_CREATE_FIRST_ADMIN.bat
echo ============================================================
pause
endlocal
