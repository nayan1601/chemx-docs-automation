<#
Register the Streamlit app as a 24x7 Windows Scheduled Task that starts on boot.
The task launches run_service_loop.ps1, which restarts Streamlit if it exits.
Run from an elevated PowerShell prompt after install_windows.ps1 and setup_auth_user.py.
#>
[CmdletBinding()]
param(
    [string]$TaskName = "ChemX Transaction Documents",
    [string]$PublicHost = "erp2.chemx.co.in",
    # Bind on all interfaces so the app is reachable on the LAN / internet.
    [string]$Address = "0.0.0.0",
    # 0 = auto: HTTPS on 443 if a TLS cert exists, else HTTP on 8501.
    # Set e.g. -Port 8443 to avoid the privileged 443 port.
    [int]$Port = 0
)

$ErrorActionPreference = "Stop"
$repoRoot = Resolve-Path "$PSScriptRoot\..\.."
$runScript = Join-Path $repoRoot "scripts\windows\run_service_loop.ps1"

if (-not (Test-Path $runScript)) {
    throw "Service loop script not found: $runScript"
}

$argument = "-NoProfile -ExecutionPolicy Bypass -File `"$runScript`" -Address `"$Address`" -Port $Port -PublicHost `"$PublicHost`""
$action = New-ScheduledTaskAction -Execute "powershell.exe" -Argument $argument -WorkingDirectory $repoRoot
$trigger = New-ScheduledTaskTrigger -AtStartup
$principal = New-ScheduledTaskPrincipal -UserId "SYSTEM" -RunLevel Highest
$settings = New-ScheduledTaskSettingsSet `
    -RestartCount 999 `
    -RestartInterval (New-TimeSpan -Minutes 1) `
    -StartWhenAvailable `
    -AllowStartIfOnBatteries `
    -DisallowStartIfOnBatteries:$false `
    -ExecutionTimeLimit (New-TimeSpan -Days 0)

Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger -Principal $principal -Settings $settings -Force | Out-Null
Write-Host "Registered 24x7 startup task: $TaskName"
Write-Host "Start now with: Start-ScheduledTask -TaskName '$TaskName'"
Write-Host "Check local health with: .\scripts\windows\health_check.ps1"
