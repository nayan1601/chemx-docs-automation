@echo off
REM ChemX - OPTIONAL Step 5b: Enable HTTPS (no Caddy, no reverse proxy).
REM Generates a self-signed TLS certificate. Streamlit then serves HTTPS
REM directly. Skip this if you only use the app on the local office network
REM over plain HTTP.
setlocal
cd /d "%~dp0..\..\..\"
echo.
echo ============================================================
echo  ChemX - Enable HTTPS (self-signed certificate)
echo ============================================================
echo  This creates secrets\tls_cert.pem and secrets\tls_key.pem.
echo  After this, START APP / auto-start will serve HTTPS on port 443.
echo.
echo  Browsers will show a one-time "not secure" warning for a
echo  self-signed cert. You can click through it, or install the
echo  certificate into "Trusted Root Certification Authorities"
echo  on the office PCs to remove the warning.
echo.
echo  If you have a REAL certificate from your domain provider,
echo  skip this and copy your cert to secrets\tls_cert.pem and
echo  your key to secrets\tls_key.pem instead.
echo.
set /p HOSTNAME="Hostname for the certificate [erp2.chemx.co.in]: "
if "%HOSTNAME%"=="" set HOSTNAME=erp2.chemx.co.in
set /p PUBIP="Public IP to include (optional, press Enter to skip): "

if "%PUBIP%"=="" (
    .venv\Scripts\python.exe scripts\make_self_signed_cert.py --host "%HOSTNAME%"
) else (
    .venv\Scripts\python.exe scripts\make_self_signed_cert.py --host "%HOSTNAME%" --ip "%PUBIP%"
)

echo.
echo Done. Restart the app (Step 4 or Step 5) to serve HTTPS.
echo.
pause
endlocal
