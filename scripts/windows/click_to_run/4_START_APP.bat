@echo off
REM ChemX - Step 4: Start the Streamlit app manually (smoke test).
REM Keep this window open while the app runs. Close it (Ctrl+C) to stop.
REM For 24/7 production use Step 5 (register auto-start) instead.
REM
REM IMPORTANT: serving HTTPS on port 443 requires Administrator. If you are
REM not elevated, either right-click this file -> Run as administrator, OR run
REM on a high port (see the -Port note below).

setlocal
cd /d "%~dp0..\..\..\"

set "TLSPORT=8443"
if not exist "secrets\tls_cert.pem" set "TLSPORT=8501"

echo.
echo ============================================================
echo  ChemX - Step 4 of 6: START APP (manual smoke test)
echo ============================================================
echo  HTTPS on port 443 if secrets\tls_cert.pem exists, else HTTP 8501.
echo  Streamlit serves TLS itself -- no Caddy/IIS reverse proxy needed.
echo  Target port this run: %TLSPORT%
echo  Press Ctrl+C in this window to stop the app.
echo ============================================================
echo.

REM --- Pre-flight: is the target port already taken? ---
netstat -ano -p tcp | findstr "LISTENING" | findstr ":%TLSPORT% " >nul 2>&1
if %ERRORLEVEL%==0 (
    echo  WARNING: Port %TLSPORT% already appears to be IN USE.
    echo  This is usually leftover Caddy or IIS from an earlier setup.
    echo.
    echo  See what is using it:
    echo      netstat -ano -p tcp ^| findstr ":%TLSPORT% "
    echo      tasklist /fi "PID eq ^<the-PID-from-above^>"
    echo.
    echo  Common fixes:
    echo    - Stop Caddy:  sc stop caddy   ^&  sc delete caddy
    echo    - Stop IIS:    iisreset /stop  ^(or: net stop W3SVC^)
    echo    - Or run ChemX on another port, e.g. 8443:
    echo        powershell -NoProfile -ExecutionPolicy Bypass -File scripts\windows\run_form_windows.ps1 -Port 8443
    echo.
    echo  Press Ctrl+C to abort, or any key to TRY starting anyway...
    pause >nul
)

powershell.exe -NoProfile -ExecutionPolicy Bypass -File "scripts\windows\run_form_windows.ps1" -Port %TLSPORT%

pause
endlocal
