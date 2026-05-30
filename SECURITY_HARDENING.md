# Security Hardening Guide — ChemX V9 on Windows Server 2025

This document covers every layer from the OS to the application.
Every item is actionable — there is no filler.

---

## 1. Security baseline comparison (V9.0 → V9.1)

| Layer | V9.0 | **V9.1 (this release)** | Improvement |
|---|---|---|---|
| Password hashing | bcrypt cost-12 | **Argon2id** (64 MB, 3 iter) | ~1000× harder to GPU-attack |
| TOTP encryption | AES-128-CBC (Fernet) | **AES-256-GCM** | 256-bit key, AEAD, NIST approved |
| Process manager | **Windows Scheduled Task** (boot trigger + auto-restart loop) | none needed | Built into Windows, no downloads |
| HTTPS | **Streamlit built-in TLS** (cert + key files) | optional IIS/nginx | No reverse proxy needed; one fewer moving part |
| Backup | Copy-Item | **Robocopy + Rclone** | Restartable, cloud offsite |
| Health check | Process-up only | **9-point deep check** | DB, FS, key, cert, disk |
| Migration | N/A | **Transparent** (bcrypt→Argon2id on login) | Zero downtime |

---

## 2. Application security

### 2.1 Argon2id parameters (OWASP 2024)

```
time_cost   = 3         # iterations (OWASP minimum: 2)
memory_cost = 65536 KB  # 64 MiB (OWASP minimum: 19 MiB)
parallelism = 4         # threads
hash_len    = 32        # bytes output
salt_len    = 16        # bytes per-hash random salt
```

Why this beats bcrypt at cost-12: A modern GPU can try bcrypt at
~1M hashes/sec; Argon2id at 64 MB requires ~64 MB of RAM per
simultaneous attack thread, so the same GPU can only try ~64 parallel
attempts (limited by its VRAM), dropping effective throughput to ~20K/sec.

### 2.2 AES-256-GCM token format

```
v2:<base64url(nonce_12B | ciphertext | gcm_tag_16B)>
```

Legacy V9.0 Fernet tokens (`gAAAAA…`) are decrypted transparently and will
be re-encrypted as AES-256-GCM on the next write (when the user logs in and
their TOTP is verified).

### 2.3 Master key

- Path: `secrets/master.key` (Windows ACL: Administrators + SYSTEM only)
- Content: 32-byte random key, URL-safe base64-encoded (44 ASCII chars)
- Env override: `CHEMX_MASTER_KEY=<base64url_32_bytes>`
- **Back this up to at least 2 off-server locations before first use.**
- For enterprise: inject via Azure Key Vault reference, AWS SSM Parameter Store,
  or HashiCorp Vault — set `CHEMX_MASTER_KEY` in the service environment.

### 2.4 Session policy

| Setting | Default | Env var |
|---|---|---|
| Absolute TTL | 12 hours | `CHEMX_SESSION_TTL_SECS` |
| Idle timeout | 30 minutes | `CHEMX_SESSION_IDLE_SECS` |
| Idle warning | 2 min before | `CHEMX_SESSION_IDLE_WARN_SECS` |
| Lockout tier 1 | 5 fails → 1 min | `CHEMX_LOCKOUT_T1_*` |
| Lockout tier 2 | 10 fails → 15 min | `CHEMX_LOCKOUT_T2_*` |
| Lockout tier 3 | 15 fails → 1 hour | `CHEMX_LOCKOUT_T3_*` |
| TOTP replay window | 90 seconds | `CHEMX_TOTP_REPLAY_WINDOW_S` |

### 2.5 `showErrorDetails = false` in production

`secrets/master.key` → the Streamlit config at `.streamlit/config.toml`
sets `showErrorDetails = false` so internal stack traces never reach the
browser.  Only users with `role=admin` see a technical details expander
(rendered server-side, not as a raw Streamlit error).

---

## 3. Windows Server 2025 OS hardening

### 3.1 Windows Defender settings (run in elevated PowerShell)

```powershell
# Enable cloud-delivered protection
Set-MpPreference -MAPSReporting Advanced
Set-MpPreference -SubmitSamplesConsent SendAllSamples

# Enable real-time protection
Set-MpPreference -DisableRealtimeMonitoring $false

# Exclude the Python venv and output dirs from real-time scan
# (prevents AV from holding PDF files during generation)
Add-MpPreference -ExclusionPath "C:\chemx-docs-automation\.venv"
Add-MpPreference -ExclusionPath "C:\chemx-docs-automation\output"

# Protect against macro + script attacks
Set-ProcessMitigation -Name python.exe -Enable DEP, ASLR

# Enable Controlled Folder Access (ransomware protection)
Set-MpPreference -EnableControlledFolderAccess Enabled
# Allow the ChemX process to write to the output folder:
Add-MpPreference -ControlledFolderAccessAllowedApplications "C:\chemx-docs-automation\.venv\Scripts\python.exe"
```

### 3.2 Windows Firewall rules

```powershell
# Block direct access to Streamlit port from outside (proxy handles it)
New-NetFirewallRule `
    -DisplayName "Block Streamlit 8501 Public" `
    -Direction Inbound -Action Block `
    -Protocol TCP -LocalPort 8501 `
    -RemoteAddress Internet

# Allow HTTPS to Streamlit (built-in TLS)
New-NetFirewallRule -DisplayName "ChemX HTTPS" -Direction Inbound -Action Allow -Protocol TCP -LocalPort 443

# Block all outbound from the Streamlit process except what it needs
# (Advanced: use Windows Defender Application Control instead)
```

### 3.3 Disable unnecessary services

```powershell
# Disable services that increase attack surface on a dedicated app server
$disable = @("Fax","XblAuthManager","XblGameSave","RemoteRegistry",
             "RemoteAccess","TapiSrv","Spooler")
foreach ($svc in $disable) {
    Set-Service $svc -StartupType Disabled -ErrorAction SilentlyContinue
}
```

### 3.4 Enable audit logging (Windows Security Event Log)

```powershell
# Log failed + successful logons (for Streamlit process account)
AuditPol /set /subcategory:"Logon" /success:enable /failure:enable
AuditPol /set /subcategory:"Account Logon" /success:enable /failure:enable

# Log process creation (detects suspicious child processes from Python)
AuditPol /set /subcategory:"Process Creation" /success:enable

# Log file access on the secrets/ directory
$acl = Get-Acl "C:\chemx-docs-automation\secrets"
$auditRule = New-Object System.Security.AccessControl.FileSystemAuditRule(
    "Everyone", "ReadData,WriteData,Delete",
    "ContainerInherit,ObjectInherit", "None",
    "Success,Failure"
)
$acl.AddAuditRule($auditRule)
Set-Acl "C:\chemx-docs-automation\secrets" $acl
```

### 3.5 Windows Update and patching

```powershell
# Enable automatic security updates
$wu = New-Object -ComObject Microsoft.Update.AutoUpdate
$wu.Settings.NotificationLevel = 4   # 4 = Auto install
$wu.Settings.Save()

# Check for outstanding updates immediately
Install-Module PSWindowsUpdate -Force
Get-WindowsUpdate | Install-WindowsUpdate -AcceptAll -AutoReboot
```

---

## 4. TLS / HTTPS (Streamlit built-in, no reverse proxy)

ChemX serves HTTPS itself using Streamlit's built-in TLS support -- there is no
Caddy, nginx, or IIS in the required path.

1. Generate a certificate (self-signed, zero downloads):

   ```
   .venv\Scripts\python.exe scripts\make_self_signed_cert.py --host erp2.chemx.co.in --ip <public-ip>
   ```

   This writes `secrets\tls_cert.pem` and `secrets\tls_key.pem`.  Or, if you
   have a real certificate from your domain provider (or win-acme /
   Let's Encrypt), copy it to those two paths instead.

2. The launcher (`run_form_windows.ps1`) and the 24x7 service loop
   (`run_service_loop.ps1`) detect the cert automatically and serve HTTPS on
   port 443.  With no cert they serve plain HTTP on 8501 (fine for a trusted
   office LAN).

3. For a self-signed cert, install it into "Trusted Root Certification
   Authorities" on the office PCs to remove the browser warning, or click
   through the one-time warning.

Certificate expiry: self-signed certs from the helper are valid 825 days.
Regenerate before expiry by re-running the helper.  A real cert renews per your
provider's process.


## 5. Database security (SQLite)

### 5.1 File permissions

```powershell
$acl = Get-Acl "C:\chemx-docs-automation\transaction_docs.db"
$acl.SetAccessRuleProtection($true, $false)
$rule = New-Object System.Security.AccessControl.FileSystemAccessRule(
    "BUILTIN\Administrators", "FullControl",
    "None", "None", "Allow"
)
$acl.AddAccessRule($rule)
# Also add the service account (LocalSystem or dedicated account)
Set-Acl "C:\chemx-docs-automation\transaction_docs.db" $acl
```

### 5.2 WAL mode (already enabled in V9)

WAL mode (`PRAGMA journal_mode=WAL`) means the backup script can copy
`transaction_docs.db` while the app is running without locking it.
Robocopy handles the concurrent read cleanly.

### 5.3 SQLCipher (optional — for encryption at rest of the whole DB)

If regulatory requirements mandate full database encryption at rest, replace
the `sqlite3` module with `sqlcipher3`:

```python
# requirements.txt addition:
# sqlcipher3-wheels>=0.5  # drop-in sqlite3 replacement

# In database.py, change:
import sqlite3
# to:
import sqlcipher3 as sqlite3
# and add to connect():
conn.execute(f"PRAGMA key='{os.environ[\"CHEMX_DB_KEY\"]}'")
```

Note: the TOTP secrets are already encrypted by the application layer
(AES-256-GCM), so SQLCipher adds a second layer.  It's not required unless
compliance mandates it.

---

## 6. Network segmentation

For a highly secure deployment:

```
Internet → (TCP 443) → Windows Firewall → Streamlit built-in TLS (port 443)
                                              ↓
                                      localhost:8501 only
                                         (Streamlit)
                                              ↓
                                      localhost:0 (SQLite)

No database network port exposed.
No Python process reachable from outside 127.0.0.1.
```

If the server is on a corporate LAN, also:
- Restrict inbound 443 to known client IP ranges
- Place behind a corporate WAF (e.g. Azure Application Gateway + WAF policy)

---

## 7. Key management in production (enterprise)

For a zero-trust key management setup, inject `CHEMX_MASTER_KEY` from:

### Azure Key Vault
```powershell
# In the Scheduled Task startup action, prepend key fetch:
$key = az keyvault secret show --vault-name ChemXVault --name chemx-master-key --query value -o tsv
[Environment]::SetEnvironmentVariable("CHEMX_MASTER_KEY", $key, "Process")
```

### HashiCorp Vault
```bash
export CHEMX_MASTER_KEY=$(vault kv get -field=key secret/chemx/master)
```

### AWS SSM Parameter Store
```powershell
$key = aws ssm get-parameter --name "/chemx/master_key" --with-decryption --query Parameter.Value --output text
[Environment]::SetEnvironmentVariable("CHEMX_MASTER_KEY", $key, "Process")
```

---

## 8. Incident response playbook

### 8.1 Compromised password
1. Sign in as admin → Users tab → Disable the user immediately.
2. Audit tab → filter actor = `<compromised_username>` to see what they did.
3. Reset the password via Users tab → admin generates temp password → forced change on next login.
4. If TOTP device is also compromised: delete + recreate the user (new TOTP secret).

### 8.2 Lost master.key
1. Restore `secrets/master.key` from backup.  **Do not restart the service until the file is restored.**
2. If backup is unavailable: every TOTP secret is permanently unreadable.
   - Run `reset_database.py` (dev only) OR manually delete `auth_users` rows.
   - Re-create all users via `setup_auth_user.py`.
   - Every user must re-scan the new QR code.

### 8.3 Compromised server
1. Stop the ChemX service: `Stop-Service ChemXDocs`
2. Revoke / rotate `CHEMX_MASTER_KEY`.
3. Force-change all user passwords: run `setup_auth_user.py` with `--force-change` for each user.
4. Audit Windows Event Log for unauthorized access.
5. Restore from a known-good backup if the DB may be tampered.

### 8.4 Database corruption
1. Stop the service.
2. Run `sqlite3 transaction_docs.db "PRAGMA integrity_check"`.
3. If corrupted: restore from `C:\ChemXBackups\<most-recent>\transaction_docs.db`.
4. Restart the service.

---

## 9. Compliance notes

| Standard | Applicable control | How V9 addresses it |
|---|---|---|
| NIST SP 800-63B | Memorized secret verifiers | Argon2id (memory-hard), no truncation, breach corpus check recommended |
| OWASP ASVS 2.1 | Authentication | Argon2id, account lockout, TOTP anti-replay, force-change |
| ISO 27001 A.9 | Access control | Role-based (admin/operator/viewer), audit log |
| PCI-DSS 8.3 | Password policy | ≥10 chars, 3-of-4 complexity |
| GDPR Art. 32 | Technical measures | Encryption at rest (AES-256-GCM TOTP, optional SQLCipher full-DB), TLS 1.2+ |

---

## 10. Checklist before going live

- [ ] `secrets/master.key` backed up to **two** off-server locations
- [ ] Windows Defender real-time protection enabled
- [ ] Firewall exposes only the HTTPS port (443); 8501 not reachable from outside
- [ ] `showErrorDetails = false` in `.streamlit/config.toml`
- [ ] TLS 1.0 and 1.1 disabled on the reverse proxy
- [ ] TLS cert present at secrets\tls_cert.pem and not near expiry
- [ ] Scheduled Task restarts app in < 15 s after crash test (kill python.exe, watch logs\windows-service.log)
- [ ] Deep health check runs every 5 min (register_health_monitor_task.ps1)
- [ ] Nightly backup task registered and tested (run backup_cloud.ps1 manually, verify restore)
- [ ] Admin user created with `--force-change` and strong temp password
- [ ] First login tested: force-change gate works, TOTP QR scanned, new password accepted
- [ ] Audit log visible in the Audit tab (admin → Audit log tab)
- [ ] `pip-audit -r requirements.txt` shows no known CVEs
- [ ] `python -m unittest discover tests` shows 63/63 passing
- [ ] `python scripts/repo_integrity_check.py` shows PASS: 84 files
