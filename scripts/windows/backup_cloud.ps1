<#
.SYNOPSIS
    Robust backup using Robocopy (local) + optional Rclone (cloud sync).

.DESCRIPTION
    Robocopy advantages over Copy-Item:
      - Restartable (picks up where it left off after interruption)
      - Excludes open/locked files gracefully
      - VSS-compatible (shadow copy support via /B flag)
      - Network-resilient with retry
      - Much faster on large output/ directories

    Rclone (optional) syncs to cloud storage after local backup:
      - Azure Blob Storage, AWS S3, Google Drive, OneDrive, Backblaze B2, etc.
      - Install: https://rclone.org/downloads/ (single binary)
      - Configure: rclone config  (creates ~/.config/rclone/rclone.conf)
      - Set $CloudRemote to e.g. "azure:chemx-backups" or "gdrive:ChemX"

.PARAMETER RepoRoot
    Repo root. Defaults to script grandparent.

.PARAMETER BackupRoot
    Local backup destination. Default C:\ChemXBackups.

.PARAMETER KeepDays
    Prune local backups older than this many days. Default 30.

.PARAMETER CloudRemote
    Rclone remote path like "azure:chemx-backups". Leave blank to skip cloud sync.
#>
[CmdletBinding()]
param(
    [string]$RepoRoot    = "",
    [string]$BackupRoot  = "C:\ChemXBackups",
    [int]   $KeepDays   = 30,
    [string]$CloudRemote = ""
)

$ErrorActionPreference = "Stop"
if (-not $RepoRoot) { $RepoRoot = Resolve-Path "$PSScriptRoot\..\.." }
$RepoRoot = (Resolve-Path $RepoRoot).Path

$stamp  = Get-Date -Format "yyyyMMdd_HHmmss"
$dest   = Join-Path $BackupRoot $stamp
New-Item -ItemType Directory -Force -Path $dest | Out-Null

# Items to back up
$items = @(
    @{ src = Join-Path $RepoRoot "transaction_docs.db"; label = "database" },
    @{ src = Join-Path $RepoRoot "secrets";             label = "secrets (master key)" },
    @{ src = Join-Path $RepoRoot "logs";                label = "logs" },
    @{ src = Join-Path $RepoRoot "output";              label = "output PDFs" }
)

Write-Host "ChemX Backup -- $stamp"
Write-Host "Destination: $dest"
Write-Host ""

foreach ($item in $items) {
    $src = $item.src
    if (-not (Test-Path $src)) {
        Write-Warning "  Skipping (not found): $($item.label) at $src"
        continue
    }
    $itemDest = Join-Path $dest (Split-Path -Leaf $src)
    Write-Host "  Backing up: $($item.label)"

    if (Test-Path -PathType Container $src) {
        # Directory: use Robocopy for reliability
        # /E = all subdirs including empty
        # /Z = restartable mode
        # /R:3 /W:5 = retry 3 times, wait 5 s
        # /NP = no progress percentage (cleaner logs)
        $rc = robocopy $src $itemDest /E /Z /R:3 /W:5 /NP /LOG+:(Join-Path $dest "robocopy.log")
        # Robocopy exit codes 0-7 are success/informational
        if ($LASTEXITCODE -gt 7) { throw "Robocopy failed for $src (exit $LASTEXITCODE)" }
        Write-Host "    OK (robocopy exit $LASTEXITCODE)"
    } else {
        # Single file
        Copy-Item $src $itemDest -Force
        $hash = (Get-FileHash $itemDest -Algorithm SHA256).Hash
        Write-Host "    OK SHA256: $hash"
    }
}

# Manifest
$manifest = @{
    timestamp  = (Get-Date).ToString("o")
    host       = $env:COMPUTERNAME
    repoRoot   = $RepoRoot
    backupPath = $dest
} | ConvertTo-Json
Set-Content (Join-Path $dest "BACKUP_MANIFEST.json") $manifest -Encoding UTF8

Write-Host ""
Write-Host "Local backup complete: $dest"

# Cloud sync via Rclone
if ($CloudRemote) {
    $rclone = Get-Command rclone -ErrorAction SilentlyContinue
    if (-not $rclone) {
        Write-Warning "rclone not found in PATH -- skipping cloud sync. Install from https://rclone.org"
    } else {
        Write-Host ""
        Write-Host "Syncing to cloud: $CloudRemote/$stamp"
        rclone copy $dest "$CloudRemote/$stamp" --progress
        if ($LASTEXITCODE -ne 0) { throw "rclone sync failed (exit $LASTEXITCODE)" }
        Write-Host "Cloud sync complete."
    }
}

# Prune old local backups
Write-Host ""
Write-Host "Pruning backups older than $KeepDays days..."
Get-ChildItem -Path $BackupRoot -Directory |
    Where-Object { $_.LastWriteTime -lt (Get-Date).AddDays(-$KeepDays) } |
    ForEach-Object {
        Remove-Item $_.FullName -Recurse -Force
        Write-Host "  Pruned: $($_.Name)"
    }

Write-Host ""
Write-Host "Backup finished successfully."
