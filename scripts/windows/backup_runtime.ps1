<#
.SYNOPSIS
    Back up ChemX Transaction Documents V9 runtime data.

.DESCRIPTION
    Copies the SQLite database, logs, generated PDFs, AND the Fernet master key
    + secrets folder to a timestamped folder under -BackupRoot.
    Old backups beyond -KeepDays are pruned.

    The master key is critical: without it, every TOTP secret in the DB is
    unrecoverable. Keep at least one off-server copy.
#>
[CmdletBinding()]
param(
    [string]$BackupRoot = "C:\ChemXBackups",
    [int]$KeepDays = 30
)

$ErrorActionPreference = "Stop"
$repoRoot = Resolve-Path "$PSScriptRoot\..\.."
$stamp = Get-Date -Format "yyyyMMdd_HHmmss"
$dest = Join-Path $BackupRoot $stamp
New-Item -ItemType Directory -Force -Path $dest | Out-Null

$items = @(
    "transaction_docs.db",
    "secrets",            # <-- contains master.key, must back up
    "logs",
    "output"
)
foreach ($item in $items) {
    $src = Join-Path $repoRoot $item
    if (Test-Path $src) {
        Copy-Item -Path $src -Destination $dest -Recurse -Force
        Write-Host "Backed up: $item"
    } else {
        Write-Warning "Skipped (not found): $item"
    }
}

# Also write a small manifest with versions so restores are unambiguous.
$manifest = @{
    timestamp = (Get-Date).ToString("o")
    host      = $env:COMPUTERNAME
    repoRoot  = $repoRoot.Path
    items     = $items
} | ConvertTo-Json -Depth 3
Set-Content -Path (Join-Path $dest "BACKUP_MANIFEST.json") -Value $manifest -Encoding UTF8

# Prune old backups.
Get-ChildItem -Path $BackupRoot -Directory -ErrorAction SilentlyContinue |
    Where-Object { $_.LastWriteTime -lt (Get-Date).AddDays(-1 * $KeepDays) } |
    ForEach-Object {
        Write-Host "Pruning old backup: $($_.FullName)"
        Remove-Item $_.FullName -Recurse -Force
    }

Write-Host ""
Write-Host "Backup complete: $dest"
Write-Host "Reminder: copy a master.key snapshot to OFF-SERVER storage at least once."
