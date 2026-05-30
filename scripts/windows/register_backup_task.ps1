<#
Register a daily backup task for ChemX runtime data.
#>
[CmdletBinding()]
param(
    [string]$TaskName = "ChemX Transaction Documents Backup",
    [string]$BackupRoot = "C:\ChemXBackups",
    [string]$At = "23:30"
)

$ErrorActionPreference = "Stop"
$repoRoot = Resolve-Path "$PSScriptRoot\..\.."
$backupScript = Join-Path $repoRoot "scripts\windows\backup_runtime.ps1"
if (-not (Test-Path $backupScript)) {
    throw "Backup script not found: $backupScript"
}

$argument = "-NoProfile -ExecutionPolicy Bypass -File `"$backupScript`" -BackupRoot `"$BackupRoot`""
$action = New-ScheduledTaskAction -Execute "powershell.exe" -Argument $argument -WorkingDirectory $repoRoot
$trigger = New-ScheduledTaskTrigger -Daily -At $At
$principal = New-ScheduledTaskPrincipal -UserId "SYSTEM" -RunLevel Highest
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -RunOnlyIfNetworkAvailable:$false

Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger -Principal $principal -Settings $settings -Force | Out-Null
Write-Host "Registered backup task: $TaskName at $At"
