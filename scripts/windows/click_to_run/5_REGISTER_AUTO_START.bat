@echo off
REM ChemX - Step 5: Register a Windows Scheduled Task that starts the app at
REM boot and restarts it if it crashes. Must be run AS ADMINISTRATOR.
REM
REM NOTE: On servers running Remote Desktop Gateway / RD Web Access / IIS,
REM port 443 is already taken by Windows. Use a different HTTPS port such as
REM 8443 (the default suggested below). Your URL becomes
REM https://erp2.chemx.co.in:8443

setlocal
cd /d "%~dp0..\..\..\"

echo.
echo ============================================================
echo  ChemX - Step 5 of 6: REGISTER 24/7 AUTO-START
echo ============================================================
echo  Requires ADMINISTRATOR. If it fails, right-click this .bat
echo  and choose "Run as administrator".
echo.
echo  Port 443 is usually taken by RD Gateway / IIS on Windows
echo  Server. Pick a free HTTPS port for ChemX (8443 recommended).
echo.
set /p APPPORT="HTTPS port for ChemX [8443]: "
if "%APPPORT%"=="" set APPPORT=8443
set /p APPHOST="Public hostname [erp2.chemx.co.in]: "
if "%APPHOST%"=="" set APPHOST=erp2.chemx.co.in

echo.
echo  Registering task: HTTPS on port %APPPORT%, host %APPHOST%
echo.
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "scripts\windows\register_startup_task.ps1" -Port %APPPORT% -PublicHost "%APPHOST%"

echo.
echo  To start the task now without rebooting:
echo    powershell.exe Start-ScheduledTask -TaskName "ChemX Transaction Documents"
echo.
echo  Then open:  https://%APPHOST%:%APPPORT%
echo.
pause
endlocal
