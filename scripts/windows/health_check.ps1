<#
Check that the local ChemX Streamlit service is responding.

Auto-detects HTTP vs HTTPS: if secrets\tls_cert.pem exists the app serves
HTTPS on port 443, otherwise plain HTTP on 8501.  Works on Windows
PowerShell 5.1 (no -SkipCertificateCheck) by installing a temporary
certificate-validation bypass for the self-signed local probe.
#>
[CmdletBinding()]
param(
    [string]$LocalHost = "127.0.0.1",
    [int]$Port = 0,                 # 0 = auto
    [switch]$CheckPublicUrl,
    [string]$PublicUrl = ""
)

$ErrorActionPreference = "Stop"
$repoRoot = Resolve-Path "$PSScriptRoot\..\.."
$certFile = Join-Path $repoRoot "secrets\tls_cert.pem"
$useTls = Test-Path $certFile
if ($Port -eq 0) { $Port = if ($useTls) { 443 } else { 8501 } }
$scheme = if ($useTls) { "https" } else { "http" }
$localUrl = "${scheme}://${LocalHost}:${Port}/_stcore/health"

# PowerShell 5.1 has no -SkipCertificateCheck; bypass validation for the
# self-signed local probe the old way, then restore it.
$savedCallback = [System.Net.ServicePointManager]::ServerCertificateValidationCallback
if ($useTls) {
    [System.Net.ServicePointManager]::ServerCertificateValidationCallback = { $true }
    try {
        [Net.ServicePointManager]::SecurityProtocol = `
            [Net.SecurityProtocolType]::Tls12 -bor [Net.SecurityProtocolType]::Tls13
    } catch {
        [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
    }
}

try {
    $local = Invoke-WebRequest -Uri $localUrl -UseBasicParsing -TimeoutSec 10
    if ($local.StatusCode -ge 200 -and $local.StatusCode -lt 300) {
        Write-Host "OK local Streamlit health: $localUrl ($($local.StatusCode))"
    } else {
        throw "Local health returned HTTP $($local.StatusCode)"
    }
} catch {
    Write-Error "Local Streamlit health check failed ($localUrl): $_"
    [System.Net.ServicePointManager]::ServerCertificateValidationCallback = $savedCallback
    exit 1
}

if ($CheckPublicUrl) {
    if (-not $PublicUrl) {
        $PublicUrl = if ($useTls) { "https://erp2.chemx.co.in" } else { "http://erp2.chemx.co.in:8501" }
    }
    try {
        $public = Invoke-WebRequest -Uri $PublicUrl -UseBasicParsing -TimeoutSec 15
        if ($public.StatusCode -ge 200 -and $public.StatusCode -lt 400) {
            Write-Host "OK public URL responded: $PublicUrl ($($public.StatusCode))"
        } else {
            throw "Public URL returned HTTP $($public.StatusCode)"
        }
    } catch {
        Write-Error "Public URL check failed: $_"
        [System.Net.ServicePointManager]::ServerCertificateValidationCallback = $savedCallback
        exit 1
    }
}

[System.Net.ServicePointManager]::ServerCertificateValidationCallback = $savedCallback
