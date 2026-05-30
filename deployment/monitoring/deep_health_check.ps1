<#
.SYNOPSIS
    Deep health check for ChemX Transaction Documents.

.DESCRIPTION
    Tests the ACTUAL system health, not just "is the process up".
    Checks run in order; any failure is reported with its specific cause.

    Checks performed:
      1. Streamlit process is alive
      2. Streamlit health endpoint responds (/_stcore/health)
      3. SQLite query test (Python can read the DB)
      4. SQLite database is readable and WAL is not stuck
      5. Output folder is writable
      6. Master key is loadable (secrets/master.key)
      7. Reverse proxy responds on HTTPS (if configured)
      8. Disk free space > threshold
      9. Certificate expiry (if HTTPS configured)

    Output:
      - Pass/Fail per check with elapsed ms
      - Overall PASS/FAIL exit code (0=pass, 1=fail)
      - Optional: POST result to a webhook URL (UptimeRobot, Slack, etc.)

.PARAMETER RepoRoot
    Path to the ChemX repo. Defaults to parent of this script directory.

.PARAMETER Port
    Streamlit port. Default 8501.

.PARAMETER PublicUrl
    Public HTTPS URL. Optional. If provided, certificate check runs.

.PARAMETER WebhookUrl
    POST health result JSON to this URL (optional, for Slack/UptimeRobot/custom).

.PARAMETER DiskFreeGbWarning
    Warn if free disk space on RepoRoot drive is below this GB. Default 2.
#>
[CmdletBinding()]
param(
    [string]$RepoRoot            = "",
    [int]   $Port                = 8501,
    [string]$PublicUrl           = "https://erp2.chemx.co.in",
    [string]$WebhookUrl          = "",
    [double]$DiskFreeGbWarning   = 2.0
)

if (-not $RepoRoot) { $RepoRoot = Resolve-Path "$PSScriptRoot\..\.." }
$RepoRoot  = (Resolve-Path $RepoRoot).Path
$localBase = "http://127.0.0.1:$Port"
$results   = @()
$allPass   = $true
$ts        = Get-Date -Format "yyyy-MM-dd HH:mm:ss"

function Check {
    param([string]$Name, [scriptblock]$Test, [bool]$Critical=$true)
    $sw = [System.Diagnostics.Stopwatch]::StartNew()
    try {
        $msg = & $Test
        $sw.Stop()
        $script:results += [PSCustomObject]@{
            check=$Name; pass=$true; msg="OK: $msg"; ms=$sw.ElapsedMilliseconds
        }
        Write-Host "  [PASS] $Name ($($sw.ElapsedMilliseconds) ms)" -ForegroundColor Green
    } catch {
        $sw.Stop()
        $script:results += [PSCustomObject]@{
            check=$Name; pass=$false; msg="FAIL: $_"; ms=$sw.ElapsedMilliseconds
        }
        Write-Host "  [FAIL] $Name -- $_" -ForegroundColor Red
        if ($Critical) { $script:allPass = $false }
    }
}

Write-Host ""
Write-Host "ChemX Deep Health Check -- $ts"
Write-Host "==================================================="

# 1. Streamlit process
Check "Streamlit process" {
    $procs = Get-Process -Name python -ErrorAction SilentlyContinue |
             Where-Object { $_.CommandLine -match "streamlit" } |
             Select-Object -First 1
    if (-not $procs) { throw "No python process with 'streamlit' in command line" }
    "PID $($procs.Id)"
} -Critical $true

# 2. Streamlit built-in health
Check "Streamlit /_stcore/health" {
    $r = Invoke-WebRequest "$localBase/_stcore/health" -UseBasicParsing -TimeoutSec 8
    if ($r.StatusCode -ne 200) { throw "HTTP $($r.StatusCode)" }
    "HTTP 200"
} -Critical $true

# 3. SQLite DB hard test (does the Python app see the same DB Streamlit does?)
Check "SQLite query via Python" {
    $py = Join-Path $RepoRoot ".venv\Scripts\python.exe"
    if (-not (Test-Path $py)) { throw "Python venv missing" }
    $out = & $py -c "from transaction_docs.database import auth_user_count; print(auth_user_count())" 2>&1
    if ($LASTEXITCODE -ne 0) { throw "Python check failed: $out" }
    "user_count=$out"
} -Critical $false

# 4. SQLite database
Check "SQLite DB readable" {
    $dbPath = Join-Path $RepoRoot "transaction_docs.db"
    if (-not (Test-Path $dbPath)) { throw "DB file not found: $dbPath" }
    $size = (Get-Item $dbPath).Length
    if ($size -eq 0) { throw "DB file is empty (0 bytes)" }
    # Check WAL file is not enormous (indicates stuck checkpoint)
    $walPath = "${dbPath}-wal"
    if (Test-Path $walPath) {
        $walSize = (Get-Item $walPath).Length
        if ($walSize -gt 100MB) { throw "WAL file is $([math]::Round($walSize/1MB,1)) MB -- checkpoint may be stuck" }
    }
    "$([math]::Round($size/1024,0)) KB"
} -Critical $true

# 5. Output folder writable
Check "Output folder writable" {
    $outDir = Join-Path $RepoRoot "output"
    New-Item -ItemType Directory -Force -Path $outDir | Out-Null
    $test = Join-Path $outDir ".health_write_test"
    [System.IO.File]::WriteAllText($test, "ok")
    Remove-Item $test -Force
    "OK"
} -Critical $true

# 6. Master key loadable
Check "Master key readable" {
    $keyPath = Join-Path $RepoRoot "secrets\master.key"
    if (-not (Test-Path $keyPath)) { throw "secrets\master.key not found!" }
    $content = Get-Content $keyPath -Raw
    $bytes   = [System.Convert]::FromBase64String($content.Trim().Replace('-','+').Replace('_','/'))
    if ($bytes.Length -ne 32) { throw "Key is $($bytes.Length) bytes (need 32)" }
    "32-byte AES-256 key present"
} -Critical $true

# 7. Disk space
Check "Disk free space" {
    $drive = Split-Path -Qualifier $RepoRoot
    $disk  = Get-PSDrive ($drive.TrimEnd(':')) -ErrorAction Stop
    $freeGb = [math]::Round($disk.Free / 1GB, 2)
    if ($freeGb -lt $script:DiskFreeGbWarning) {
        throw "Only $freeGb GB free on $drive (warning threshold: $($script:DiskFreeGbWarning) GB)"
    }
    "$freeGb GB free on $drive"
} -Critical $false

# 8. Public HTTPS URL + certificate expiry
if ($PublicUrl -and $PublicUrl.StartsWith("https://")) {
    Check "HTTPS public URL" {
        try {
            $r = Invoke-WebRequest $PublicUrl -UseBasicParsing -TimeoutSec 12
            "HTTP $($r.StatusCode)"
        } catch {
            throw $_
        }
    } -Critical $false

    Check "TLS certificate expiry" {
        $uri  = [System.Uri]$PublicUrl
        $tcp  = New-Object System.Net.Sockets.TcpClient($uri.Host, 443)
        $ssl  = New-Object System.Net.Security.SslStream($tcp.GetStream())
        $ssl.AuthenticateAsClient($uri.Host)
        $cert = New-Object System.Security.Cryptography.X509Certificates.X509Certificate2($ssl.RemoteCertificate)
        $exp  = $cert.NotAfter
        $days = ($exp - (Get-Date)).Days
        $ssl.Close(); $tcp.Close()
        if ($days -lt 14) { throw "Certificate expires in $days days ($exp)" }
        "Expires in $days days ($exp)"
    } -Critical $false
}

Write-Host "==================================================="
$passCount = ($results | Where-Object { $_.pass }).Count
$failCount = ($results | Where-Object { -not $_.pass }).Count
$summary   = "Checks: $($results.Count) total, $passCount passed, $failCount failed"
Write-Host $summary
if ($allPass) {
    Write-Host "OVERALL: PASS" -ForegroundColor Green
} else {
    Write-Host "OVERALL: FAIL" -ForegroundColor Red
}
Write-Host ""

# Optional webhook notification
if ($WebhookUrl) {
    $payload = @{
        timestamp  = $ts
        overall    = if ($allPass) { "pass" } else { "fail" }
        summary    = $summary
        checks     = $results | ForEach-Object { @{check=$_.check;pass=$_.pass;msg=$_.msg;ms=$_.ms} }
    } | ConvertTo-Json -Depth 4
    try {
        Invoke-RestMethod -Uri $WebhookUrl -Method POST -Body $payload -ContentType "application/json" | Out-Null
        Write-Host "Webhook notified: $WebhookUrl"
    } catch {
        Write-Warning "Webhook failed: $_"
    }
}

exit $(if ($allPass) { 0 } else { 1 })
