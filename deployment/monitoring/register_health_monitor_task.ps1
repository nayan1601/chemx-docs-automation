<#
.SYNOPSIS
    Register a Windows Scheduled Task that runs deep_health_check.ps1 every 5 minutes.
    Failed checks trigger a Windows Event Log entry that can be caught by monitoring tools.
#>
[CmdletBinding()]
param(
    [string]$RepoRoot   = "",
    [string]$WebhookUrl = ""   # Optional: Slack/Teams/UptimeRobot webhook
)

if (-not $RepoRoot) { $RepoRoot = Resolve-Path "$PSScriptRoot\..\.." }
$script = Join-Path $RepoRoot "deployment\monitoring\deep_health_check.ps1"

$action  = New-ScheduledTaskAction `
    -Execute "powershell.exe" `
    -Argument "-NonInteractive -ExecutionPolicy Bypass -File `"$script`" -RepoRoot `"$RepoRoot`" -WebhookUrl `"$WebhookUrl`""

$trigger = New-ScheduledTaskTrigger -RepetitionInterval (New-TimeSpan -Minutes 5) -Once -At (Get-Date)
$settings = New-ScheduledTaskSettingsSet `
    -ExecutionTimeLimit (New-TimeSpan -Minutes 2) `
    -RestartCount 0 `
    -MultipleInstances IgnoreNew

$taskName = "ChemX Health Monitor"
Unregister-ScheduledTask -TaskName $taskName -Confirm:$false -ErrorAction SilentlyContinue
Register-ScheduledTask `
    -TaskName $taskName `
    -Action $action `
    -Trigger $trigger `
    -Settings $settings `
    -RunLevel Highest `
    -Force | Out-Null

Write-Host "Health monitor registered: '$taskName' (every 5 min)"
Write-Host "Manual run: Start-ScheduledTask -TaskName '$taskName'"
