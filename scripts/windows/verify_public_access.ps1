<#
Verify DNS, local Streamlit health, public HTTPS access, and the Windows startup task.
Run this on Windows Server 2025 after configuring the reverse proxy and starting the task.
#>
[CmdletBinding()]
param(
    [string]$HostName = "erp2.chemx.co.in",
    [string]$PublicUrl = "https://erp2.chemx.co.in",
    [string]$LocalHealthUrl = "http://127.0.0.1:8501/_stcore/health",
    [string]$TaskName = "ChemX Transaction Documents"
)

$ErrorActionPreference = "Stop"

Write-Host "== DNS =="
try {
    $dns = Resolve-DnsName -Name $HostName -ErrorAction Stop
    $dns | Format-Table -AutoSize
} catch {
    Write-Error "DNS lookup failed for $HostName. Fix DNS before public access will work. $_"
    exit 1
}

Write-Host "== TCP 443 =="
$tcp443 = Test-NetConnection -ComputerName $HostName -Port 443 -WarningAction SilentlyContinue
if (-not $tcp443.TcpTestSucceeded) {
    Write-Error "TCP 443 is not reachable for $HostName. Check firewall/NAT/reverse proxy."
    exit 1
}
Write-Host "OK TCP 443 reachable for $HostName"

Write-Host "== Windows task =="
try {
    $task = Get-ScheduledTask -TaskName $TaskName -ErrorAction Stop
    $info = Get-ScheduledTaskInfo -TaskName $TaskName -ErrorAction Stop
    Write-Host "Task state: $($task.State); LastRunTime: $($info.LastRunTime); LastTaskResult: $($info.LastTaskResult)"
} catch {
    Write-Error "Scheduled Task '$TaskName' not found. Run scripts\windows\register_startup_task.ps1 first. $_"
    exit 1
}

Write-Host "== Local Streamlit health =="
try {
    $local = Invoke-WebRequest -Uri $LocalHealthUrl -UseBasicParsing -TimeoutSec 10
    if ($local.StatusCode -lt 200 -or $local.StatusCode -ge 300) {
        throw "HTTP $($local.StatusCode)"
    }
    Write-Host "OK local health: $LocalHealthUrl ($($local.StatusCode))"
} catch {
    Write-Error "Local Streamlit health failed. Check logs/windows-service.log and logs/streamlit-service-console.log. $_"
    exit 1
}

Write-Host "== Public HTTPS =="
try {
    $public = Invoke-WebRequest -Uri $PublicUrl -UseBasicParsing -TimeoutSec 15
    if ($public.StatusCode -lt 200 -or $public.StatusCode -ge 400) {
        throw "HTTP $($public.StatusCode)"
    }
    Write-Host "OK public URL: $PublicUrl ($($public.StatusCode))"
} catch {
    Write-Error "Public URL failed. Check TLS binding and reverse proxy WebSocket/proxy rules. $_"
    exit 1
}

Write-Host "Public access verification passed. Open $PublicUrl in a browser."
