<#
24x7 Windows runner for ChemX -- WITHOUT NSSM and WITHOUT Caddy.
Launched by the Windows Scheduled Task (register_startup_task.ps1) at boot.
If Streamlit exits or crashes, the loop restarts it after a short delay.

HTTPS is served directly by Streamlit when secrets\tls_cert.pem +
secrets\tls_key.pem exist.  No reverse proxy needed.
#>
[CmdletBinding()]
param(
    [string]$Address = "0.0.0.0",
    [int]$Port = 0,                       # 0 = auto (443 if TLS else 8501)
    [string]$PublicHost = "erp2.chemx.co.in",
    [int]$RestartDelaySeconds = 10
)

$ErrorActionPreference = "Stop"
$repoRoot = Resolve-Path "$PSScriptRoot\..\.."
Set-Location $repoRoot

$python = Join-Path $repoRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $python)) {
    throw "Virtual environment missing at $python. Run install_windows.ps1 first."
}

$certFile = Join-Path $repoRoot "secrets\tls_cert.pem"
$keyFile  = Join-Path $repoRoot "secrets\tls_key.pem"
$useTls = (Test-Path $certFile) -and (Test-Path $keyFile)
if ($Port -eq 0) { $Port = if ($useTls) { 443 } else { 8501 } }
$scheme = if ($useTls) { "https" } else { "http" }

$logsDir = Join-Path $repoRoot "logs"
New-Item -ItemType Directory -Force -Path $logsDir | Out-Null
$env:DOC_APP_PUBLIC_URL = "${scheme}://${PublicHost}:${Port}"
$env:STREAMLIT_SERVER_HEADLESS = "true"
$env:STREAMLIT_BROWSER_GATHER_USAGE_STATS = "false"

while ($true) {
    $timestamp = Get-Date -Format "yyyy-MM-dd HH:mm:ss"
    Add-Content -Path (Join-Path $logsDir "windows-service.log") `
        -Value "$timestamp starting Streamlit ($scheme) on ${Address}:${Port}"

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
        $argList += @("--server.sslCertFile", $certFile, "--server.sslKeyFile", $keyFile)
    }

    & $python @argList *> (Join-Path $logsDir "streamlit-service-console.log")

    $exitCode = $LASTEXITCODE
    $timestamp = Get-Date -Format "yyyy-MM-dd HH:mm:ss"
    Add-Content -Path (Join-Path $logsDir "windows-service.log") `
        -Value "$timestamp Streamlit exited with code $exitCode; restarting in $RestartDelaySeconds s"
    Start-Sleep -Seconds $RestartDelaySeconds
}
