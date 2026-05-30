<#
.SYNOPSIS
    Back up the Fernet master key to a chosen folder.

.DESCRIPTION
    Prompts for a destination folder if -Destination is not given. Copies
    secrets\master.key to a timestamped filename so multiple backups don't
    overwrite each other. Prints the SHA256 hash so the operator can verify
    the off-server copy is identical.
#>
[CmdletBinding()]
param(
    [string]$Destination = ""
)

$ErrorActionPreference = "Stop"
Set-Location (Resolve-Path "$PSScriptRoot\..\..")
$src = Join-Path (Get-Location) "secrets\master.key"
if (-not (Test-Path $src)) {
    throw "secrets\master.key not found. Run install_windows.ps1 first."
}

if (-not $Destination) {
    Write-Host ""
    Write-Host "Where should master.key be backed up to?"
    Write-Host "  Examples:  D:\Backups\ChemX     or    \\fileserver\backups\ChemX"
    Write-Host "  Use an OFF-SERVER location whenever possible."
    $Destination = Read-Host "Backup folder"
}

if (-not (Test-Path $Destination)) {
    New-Item -ItemType Directory -Force -Path $Destination | Out-Null
}

$stamp = Get-Date -Format "yyyyMMdd_HHmmss"
$dest = Join-Path $Destination "master.key.$stamp"
Copy-Item -Path $src -Destination $dest -Force

$srcHash = (Get-FileHash $src -Algorithm SHA256).Hash
$dstHash = (Get-FileHash $dest -Algorithm SHA256).Hash

Write-Host ""
Write-Host "============================================================"
Write-Host " Master key backed up."
Write-Host "============================================================"
Write-Host " Source: $src"
Write-Host " Backup: $dest"
Write-Host " SHA256: $srcHash"
if ($srcHash -ne $dstHash) {
    throw "SHA256 MISMATCH! Backup is corrupted, do NOT trust it."
}
Write-Host ""
Write-Host " Verified: source and backup are byte-identical."
Write-Host " Reminder: store at least one copy OFF this server (USB / cloud / safe)."
Write-Host ""
