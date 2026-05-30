<#
Start the ChemX Streamlit app on Windows -- WITHOUT NSSM and WITHOUT Caddy.

HTTPS is served directly by Streamlit when a certificate is present at
secrets\tls_cert.pem + secrets\tls_key.pem (generate one with
scripts\make_self_signed_cert.py, or drop in a real cert).  No reverse proxy
is needed.

  - Cert present  -> HTTPS on -Port (default 443), bound to all interfaces
  - Cert absent   -> HTTP  on -Port (default 8501), bound to all interfaces
                     (fine on a trusted office LAN; use HTTPS for internet)

For 24x7 production use register_startup_task.ps1 (a Windows Scheduled Task),
which calls run_service_loop.ps1.  No third-party service manager required.
#>
[CmdletBinding()]
param(
    [string]$Address = "0.0.0.0",
    [int]$Port = 0,                       # 0 = auto (443 if TLS, else 8501)
    [string]$PublicHost = "erp2.chemx.co.in",
    [string]$CertFile = "",
    [string]$KeyFile = ""
)

$ErrorActionPreference = "Stop"
Set-Location (Resolve-Path "$PSScriptRoot\..\..")
$repoRoot = Get-Location

$python = Join-Path $repoRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $python)) {
    throw "Virtual environment missing. Run scripts\windows\install_windows.ps1 first."
}

# Resolve cert/key (defaults under secrets\)
if (-not $CertFile) { $CertFile = Join-Path $repoRoot "secrets\tls_cert.pem" }
if (-not $KeyFile)  { $KeyFile  = Join-Path $repoRoot "secrets\tls_key.pem" }
$useTls = (Test-Path $CertFile) -and (Test-Path $KeyFile)

if ($Port -eq 0) { $Port = if ($useTls) { 443 } else { 8501 } }

$scheme = if ($useTls) { "https" } else { "http" }
$env:DOC_APP_PUBLIC_URL = "${scheme}://${PublicHost}:${Port}"
$env:STREAMLIT_SERVER_HEADLESS = "true"
$env:STREAMLIT_BROWSER_GATHER_USAGE_STATS = "false"

Write-Host ""
Write-Host "============================================================"
Write-Host " ChemX - starting ($scheme) on ${Address}:${Port}"
Write-Host "============================================================"
if ($Port -lt 1024) {
    Write-Host " NOTE: binding to port $Port requires running as Administrator."
}
if ($useTls) {
    Write-Host " TLS: ENABLED"
    Write-Host "   cert: $CertFile"
    Write-Host "   key:  $KeyFile"
    Write-Host " Open:  https://${PublicHost}:${Port}"
} else {
    Write-Host " TLS: not configured (serving plain HTTP)."
    Write-Host " Open:  http://${PublicHost}:${Port}   (or http://<server-ip>:${Port})"
    Write-Host " For HTTPS, run: .venv\Scripts\python.exe scripts\make_self_signed_cert.py --host ${PublicHost}"
    Write-Host " then restart this script."
}
Write-Host " Press Ctrl+C to stop."
Write-Host ""

$argList = @(
    "-m", "streamlit", "run", "streamlit_input_form.py",
    "--server.address", $Address,
    "--server.port", $Port,
    "--server.headless", "true",
    "--server.fileWatcherType", "none",
    "--browser.gatherUsageStats", "false",
    "--browser.serverAddress", $PublicHost
)
if ($useTls) {
    $argList += @("--server.sslCertFile", $CertFile, "--server.sslKeyFile", $KeyFile)
}

& $python @argList
