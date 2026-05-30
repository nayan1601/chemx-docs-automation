<#
.SYNOPSIS
    Create the first ChemX administrator (interactive, newbie-friendly).

.DESCRIPTION
    Prompts for username / full name / password (twice). Validates the password
    against the V9 policy in PowerShell BEFORE shelling out to Python, so the
    user gets immediate feedback if it doesn't meet the requirements.
    Then runs setup_auth_user.py with --force-change so the user is required
    to set a new password on first login.
#>
[CmdletBinding()]
param(
    [string]$Username = "",
    [string]$FullName = "",
    [ValidateSet("admin","operator","viewer")]
    [string]$Role = "admin"
)

$ErrorActionPreference = "Stop"
Set-Location (Resolve-Path "$PSScriptRoot\..\..")
$repoRoot = (Get-Location).Path
$python = Join-Path $repoRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $python)) {
    throw "Virtual environment missing. Run install_windows.ps1 first."
}

Write-Host ""
Write-Host "============================================================"
Write-Host " ChemX V9 - Create administrator"
Write-Host "============================================================"
Write-Host ""

if (-not $Username) {
    $Username = Read-Host "Username (letters, digits, dot, underscore)"
}
if (-not $FullName) {
    $FullName = Read-Host "Full name (shown in the UI)"
}

function Test-PasswordPolicy {
    param([string]$pw)
    if ($pw.Length -lt 10) {
        return "Password must be at least 10 characters."
    }
    $classes = 0
    if ($pw -cmatch '[A-Z]') { $classes++ }
    if ($pw -cmatch '[a-z]') { $classes++ }
    if ($pw -match  '[0-9]') { $classes++ }
    if ($pw -match  '[^A-Za-z0-9]') { $classes++ }
    if ($classes -lt 3) {
        return "Password must include at least three of: uppercase, lowercase, digit, symbol."
    }
    return $null
}

$plainPw = $null
while ($true) {
    $sec1 = Read-Host "Password" -AsSecureString
    $bstr = [System.Runtime.InteropServices.Marshal]::SecureStringToBSTR($sec1)
    try {
        $pw1 = [System.Runtime.InteropServices.Marshal]::PtrToStringAuto($bstr)
    } finally {
        [System.Runtime.InteropServices.Marshal]::ZeroFreeBSTR($bstr)
    }
    $err = Test-PasswordPolicy $pw1
    if ($err) {
        Write-Host "  $err"
        continue
    }
    $sec2 = Read-Host "Confirm password" -AsSecureString
    $bstr2 = [System.Runtime.InteropServices.Marshal]::SecureStringToBSTR($sec2)
    try {
        $pw2 = [System.Runtime.InteropServices.Marshal]::PtrToStringAuto($bstr2)
    } finally {
        [System.Runtime.InteropServices.Marshal]::ZeroFreeBSTR($bstr2)
    }
    if ($pw1 -cne $pw2) {
        Write-Host "  Passwords don't match. Try again."
        continue
    }
    $plainPw = $pw1
    break
}

Write-Host ""
Write-Host "Creating user '$Username' (role=$Role, force-change=ON) ..."
& $python setup_auth_user.py --username $Username --password $plainPw `
    --full-name $FullName --role $Role --force-change

if ($LASTEXITCODE -ne 0) {
    throw "User creation failed."
}

# Zero out our local copy of the password.
$plainPw = "x" * 200; Remove-Variable plainPw -ErrorAction SilentlyContinue

Write-Host ""
Write-Host "============================================================"
Write-Host " USER CREATED."
Write-Host "============================================================"
Write-Host ""
Write-Host " A QR image was saved to secrets\auth_qr_$Username.png"
Write-Host " A backup secret file was saved to secrets\auth_secret_$Username.txt"
Write-Host ""
Write-Host " NEXT STEPS for this user:"
Write-Host "   1. Open the QR image (right-click > Open with > Photos)."
Write-Host "   2. In Microsoft Authenticator / Google Authenticator / Authy:"
Write-Host "        Add account > Scan QR code."
Write-Host "   3. DELETE both files in secrets\ once added in the app."
Write-Host "   4. Start the app and sign in:"
Write-Host "        scripts\windows\click_to_run\4_START_APP.bat"
Write-Host "   5. First login forces a password change (because of --force-change)."
Write-Host ""
