<#
.SYNOPSIS
    Install ChemX Transaction Documents V9 on Windows Server 2025.

.DESCRIPTION
    Run from the repository root in an ELEVATED PowerShell window.
    Detects Python, creates the venv, installs pinned dependencies, initialises
    the database, generates the Fernet master key, and tells you exactly what
    to do next (back up the master key, create the first admin).

.PARAMETER PythonCommand
    Python launcher invocation. Default tries "py -3.12", falls back to "py -3.11" / "python".

.PARAMETER PublicUrl
    Public HTTPS URL used by preflight check. Set to your reverse-proxy hostname.

.PARAMETER SkipPreflight
    Skip the preflight DNS / TLS check (useful before the reverse proxy is configured).
#>
[CmdletBinding()]
param(
    [string]$PythonCommand = "",
    [string]$PublicUrl = "https://erp2.chemx.co.in",
    [switch]$SkipPreflight
)

$ErrorActionPreference = "Stop"
Set-Location (Resolve-Path "$PSScriptRoot\..\..")
$repoRoot = (Get-Location).Path

Write-Host ""
Write-Host "============================================================"
Write-Host " ChemX Transaction Documents V9 - Windows installer"
Write-Host "============================================================"
Write-Host " Repo root  : $repoRoot"
Write-Host " Public URL : $PublicUrl"
Write-Host ""

# ---------------------------------------------------------------------------
# 1. Detect Python.
# ---------------------------------------------------------------------------
function Test-PythonCommand {
    param([string]$cmd)
    try {
        $out = & cmd /c "$cmd --version 2>&1"
        return ($LASTEXITCODE -eq 0)
    } catch {
        return $false
    }
}

if (-not $PythonCommand) {
    foreach ($candidate in @("py -3.12", "py -3.11", "py -3", "python", "python3")) {
        if (Test-PythonCommand $candidate) {
            $PythonCommand = $candidate
            break
        }
    }
}
if (-not $PythonCommand) {
    throw "No Python found. Install Python 3.11 or 3.12 from https://www.python.org/downloads/windows/ (tick 'Add to PATH' during install)."
}
Write-Host "[1/6] Using Python: $PythonCommand"

# ---------------------------------------------------------------------------
# 2. Create the virtual environment.
# ---------------------------------------------------------------------------
if (-not (Test-Path ".venv")) {
    Write-Host "[2/6] Creating virtual environment .venv ..."
    Invoke-Expression "$PythonCommand -m venv .venv"
} else {
    Write-Host "[2/6] Virtual environment .venv already exists, reusing."
}

$python = Join-Path $repoRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $python)) {
    throw "Virtual environment Python not found at $python"
}

# ---------------------------------------------------------------------------
# 3. Install pinned dependencies.
# ---------------------------------------------------------------------------
Write-Host "[3/6] Upgrading pip and installing requirements.txt ..."
& $python -m pip install --upgrade pip --quiet
& $python -m pip install -r requirements.txt
if ($LASTEXITCODE -ne 0) { throw "pip install failed." }

# ---------------------------------------------------------------------------
# 4. Create runtime folders.
# ---------------------------------------------------------------------------
Write-Host "[4/6] Creating runtime folders ..."
New-Item -ItemType Directory -Force -Path output, logs, secrets, master_exports | Out-Null

if (-not (Test-Path ".streamlit\config.toml")) {
    throw "Missing .streamlit\config.toml server configuration."
}

# ---------------------------------------------------------------------------
# 5. Initialise DB + generate master key.
#    init_database.py also calls ensure_master_key() which writes secrets/master.key.
# ---------------------------------------------------------------------------
Write-Host "[5/6] Initialising database and master key ..."
& $python init_database.py
if ($LASTEXITCODE -ne 0) { throw "init_database.py failed." }

# Lock down the secrets folder ACL: only Administrators + SYSTEM can read/write.
try {
    $secretsPath = Join-Path $repoRoot "secrets"
    $acl = Get-Acl $secretsPath
    $acl.SetAccessRuleProtection($true, $false)   # disable inheritance, drop existing
    $admins = New-Object System.Security.AccessControl.FileSystemAccessRule(
        "BUILTIN\Administrators", "FullControl",
        "ContainerInherit,ObjectInherit", "None", "Allow"
    )
    $system = New-Object System.Security.AccessControl.FileSystemAccessRule(
        "NT AUTHORITY\SYSTEM", "FullControl",
        "ContainerInherit,ObjectInherit", "None", "Allow"
    )
    $acl.AddAccessRule($admins)
    $acl.AddAccessRule($system)
    Set-Acl -Path $secretsPath -AclObject $acl
    Write-Host "      Locked down ACL on $secretsPath (Administrators + SYSTEM only)."
} catch {
    Write-Warning "Could not lock secrets/ ACL automatically: $_"
    Write-Warning "Manually restrict it: right-click secrets/ > Properties > Security."
}

# ---------------------------------------------------------------------------
# 6. Preflight (DNS + TLS) -- optional pre-reverse-proxy.
# ---------------------------------------------------------------------------
if (-not $SkipPreflight) {
    Write-Host "[6/6] Running preflight against $PublicUrl ..."
    try {
        & $python preflight_check.py --public-url $PublicUrl --production
    } catch {
        Write-Warning "Preflight failed: $_"
        Write-Warning "This is expected if the reverse proxy isn't configured yet. Re-run later or pass -SkipPreflight."
    }
} else {
    Write-Host "[6/6] Skipped preflight (--SkipPreflight)."
}

Write-Host ""
Write-Host "============================================================"
Write-Host " INSTALL COMPLETE."
Write-Host "============================================================"
Write-Host ""
Write-Host " >>> CRITICAL FIRST-RUN STEP <<<"
Write-Host " Back up the Fernet master key NOW, before creating any user."
Write-Host " Run:"
Write-Host "   .\scripts\windows\click_to_run\3_BACKUP_MASTER_KEY.bat"
Write-Host " OR manually copy secrets\master.key to a secure off-server location."
Write-Host " Losing this key makes every TOTP secret in the DB unrecoverable."
Write-Host ""
Write-Host " NEXT STEPS:"
Write-Host "   1. Back up master key   -> 3_BACKUP_MASTER_KEY.bat"
Write-Host "   2. Create first admin   -> 2_CREATE_FIRST_ADMIN.bat"
Write-Host "   3. Smoke test the app   -> 4_START_APP.bat"
Write-Host "   4. Register 24/7 task   -> 5_REGISTER_AUTO_START.bat"
Write-Host "   5. Register daily backup-> 6_REGISTER_BACKUPS.bat"
Write-Host "   6. Verify health        -> 7_CHECK_HEALTH.bat"
Write-Host ""
