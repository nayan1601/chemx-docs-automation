# Windows Server 2025 24x7 deployment for `erp2.chemx.co.in` (V9)

This is the production-target reference for running the ChemX document form
24x7 on Windows Server 2025.

> **Newbies should start with [`SETUP_WINDOWS.md`](../SETUP_WINDOWS.md)** —
> it walks through the same flow with double-clickable `.bat` files.
> This document is the *reference* counterpart for operators who want every
> PowerShell command laid out explicitly.

## 1. Production architecture

```text
Users
  ↓ HTTPS
https://erp2.chemx.co.in
  ↓ reverse proxy with WebSocket support
http://127.0.0.1:8501
  ↓
Windows Scheduled Task: ChemX Transaction Documents
  ↓
scripts/windows/run_service_loop.ps1
  ↓
.venv/Scripts/python.exe -m streamlit run streamlit_input_form.py
```

Why this structure:

- Streamlit stays bound to `127.0.0.1:8501`, so it is not directly exposed
  to the internet.
- IIS/ARR, Nginx, or your load balancer owns HTTPS/TLS for `erp2.chemx.co.in`.
- A Windows Scheduled Task starts at boot as `SYSTEM`.
- `run_service_loop.ps1` keeps the app alive 24x7 and restarts Streamlit
  if it exits.
- Runtime data stays local in `transaction_docs.db`, `output/`,
  `secrets/`, and `logs/`.

## 2. Server prerequisites

Install these once on the Windows server:

1. Windows Server 2025 fully patched.
2. Python 3.12 (3.11 is also supported) from python.org, with
   **Add python.exe to PATH** enabled.
3. Git for Windows (optional; required if you want `git pull` upgrades).
4. A reverse proxy for HTTPS on `erp2.chemx.co.in`:
   - IIS with ARR + URL Rewrite, or
   - Nginx for Windows, or
   - an existing firewall/load-balancer proxy.

## 3. DNS, TLS, and firewall

- DNS `erp2.chemx.co.in` must point to the Windows server or to the proxy
  in front of it.
- Install a valid HTTPS certificate for `erp2.chemx.co.in` on the reverse
  proxy.
- Open inbound TCP 443 publicly.
- Keep TCP 8501 local-only if proxy is on the same server.
- If the reverse proxy is on a different server, restrict TCP 8501 to that
  proxy IP only.
- Enable WebSocket forwarding; Streamlit requires WebSockets.

## 4. Install the app

Open PowerShell **as Administrator** from the repository root:

```powershell
Set-ExecutionPolicy -ExecutionPolicy RemoteSigned -Scope Process
.\scripts\windows\install_windows.ps1 -PublicUrl "https://erp2.chemx.co.in"
```

The installer:

- detects Python (`py -3.12`, falls back to `py -3.11`, then `python`);
- creates `.venv` if missing;
- installs `requirements.txt` (PyMuPDF, Streamlit, bcrypt, pyotp,
  cryptography, …);
- creates `output/`, `logs/`, `secrets/`, `master_exports/`;
- runs `init_database.py` (empty DB, no seed data);
- generates `secrets/master.key` (Fernet master) with 0600 perms and an
  ACL restricted to Administrators + SYSTEM;
- runs the production preflight unless `-SkipPreflight` is passed.

> **>>> CRITICAL FIRST-RUN STEP <<<**
> Back up `secrets/master.key` to an off-server location BEFORE creating
> any user. Losing this file means every TOTP secret in the database
> becomes unrecoverable and every user must be re-enrolled.

```powershell
.\scripts\windows\backup_master_key.ps1
```

The script prompts for a backup folder, copies the file with a
timestamp suffix, and verifies the SHA256 hash byte-by-byte.

## 5. Create the first login user

The newbie-friendly way:

```powershell
.\scripts\windows\create_first_admin.ps1
```

The script prompts for username, full name, and password twice, validates
the password against the V9 policy (≥10 chars, ≥3 of 4 character classes)
BEFORE calling Python, and passes `--force-change` so the user is forced
to set a new password on first login.

The advanced way (if you're scripting):

```powershell
.\.venv\Scripts\python.exe setup_auth_user.py `
    --username admin `
    --full-name "Administrator" `
    --role admin `
    --force-change
```

Both flows save a QR PNG and a backup secret text file under `secrets/`.
Scan the QR in Authy / Google Authenticator / Microsoft Authenticator,
then DELETE both files from `secrets/`.

## 6. Manual test before 24x7 service

```powershell
.\scripts\windows\run_form_windows.ps1 -PublicUrl "https://erp2.chemx.co.in" -Port 8501
```

Local test on the server:

```text
http://127.0.0.1:8501
```

Health check (V9 has both Streamlit's built-in probe AND a custom one):

```powershell
# Streamlit's built-in probe (always works)
Invoke-WebRequest -Uri "http://127.0.0.1:8501/_stcore/health" -UseBasicParsing

# V9's custom JSON health endpoint (returns version + user count + ts)
Invoke-WebRequest -Uri "http://127.0.0.1:8501/?health=1" -UseBasicParsing | Select -Expand Content
```

Public test through the reverse proxy:

```text
https://erp2.chemx.co.in
https://erp2.chemx.co.in/?health=1
```

## 7. Register 24x7 startup task

After manual testing works:

```powershell
.\scripts\windows\register_startup_task.ps1 `
    -PublicUrl "https://erp2.chemx.co.in" -Port 8501
Start-ScheduledTask -TaskName "ChemX Transaction Documents"
```

Check task status:

```powershell
Get-ScheduledTask -TaskName "ChemX Transaction Documents"
Get-ScheduledTaskInfo -TaskName "ChemX Transaction Documents"
```

Stop/restart:

```powershell
Stop-ScheduledTask  -TaskName "ChemX Transaction Documents"
Start-ScheduledTask -TaskName "ChemX Transaction Documents"
```

Service-loop logs:

```text
logs/windows-service.log
logs/streamlit-service-console.log
```

## 8. Daily backup task

Register a daily backup of the SQLite database, master key, logs, and
generated PDFs:

```powershell
.\scripts\windows\register_backup_task.ps1 -BackupRoot "C:\ChemXBackups" -At "23:30"
```

Manual backup anytime:

```powershell
.\scripts\windows\backup_runtime.ps1 -BackupRoot "C:\ChemXBackups"
```

**V9** `backup_runtime.ps1` includes the `secrets/` folder (with the
master key) and writes a `BACKUP_MANIFEST.json` so restores are unambiguous.

## 9. Required folders and files

`preflight_check.py` and `scripts/repo_integrity_check.py` verify that
these exist:

```text
.streamlit/config.toml
config/field_boxes.json
templates_pdf/WT_TEMPLATE.pdf
templates_pdf/DC_TEMPLATE.pdf
templates_pdf/INVOICE_TEMPLATE.pdf
templates_pdf/COA_TEMPLATE.pdf
templates_pdf/MSDS_TEMPLATE.pdf
source_filled_templates/WT_FILLED_REFERENCE.pdf
source_filled_templates/DC_FILLED_REFERENCE.pdf
source_filled_templates/INVOICE_FILLED_REFERENCE.pdf
source_filled_templates/COA_FILLED_REFERENCE.pdf
output/
logs/
secrets/                              (V9)
master_exports/
transaction_docs.db
scripts/windows/*.ps1
scripts/windows/click_to_run/*.bat    (V9)
transaction_docs/crypto.py            (V9)
transaction_docs/validation.py        (V9)
```

Runtime outputs:

```text
transaction_docs.db
secrets/master.key                    (V9)
output/*.pdf
logs/app.log
logs/errors.log
logs/audit.jsonl
logs/windows-service.log
logs/streamlit-service-console.log
master_exports/
```

## 10. Reverse proxy setup

Streamlit listens locally at `http://127.0.0.1:8501`. You can access the
app from `https://erp2.chemx.co.in` only after a reverse proxy is configured.

### Option A — IIS / ARR

1. Install IIS, **WebSocket Protocol**, **URL Rewrite**, and
   **Application Request Routing (ARR)**.
2. In IIS Manager, enable
   **Application Request Routing > Server Proxy Settings > Enable proxy**.
3. Create or select the IIS site bound to `erp2.chemx.co.in` on HTTPS 443.
4. Bind a valid TLS certificate for `erp2.chemx.co.in`.
5. Copy the sample config from `deployment/reverse_proxy/iis_web.config`
   into the IIS site root, or copy the rewrite rule into IIS Manager.
   The rule proxies all traffic to `http://127.0.0.1:8501` and sets the
   forwarded HTTPS/host headers + the security headers (HSTS, CSP, etc.).

### Option B — Nginx

Copy and adapt `deployment/reverse_proxy/nginx_erp2.conf`. Update the
certificate paths, then reload Nginx. The sample includes WebSocket
upgrade headers required by Streamlit.

Required proxy behaviour for either option:

- Preserve `Host` header.
- Forward `X-Forwarded-Proto: https`.
- Enable WebSocket upgrade headers.
- Use a valid TLS certificate.
- Keep request body size comfortably above expected uploads/downloads
  (25 MB matches Streamlit's max).

## 11. Verify public access

After DNS, HTTPS, reverse proxy, and the Scheduled Task are configured:

```powershell
.\scripts\windows\verify_public_access.ps1
```

This checks:

- DNS resolution for `erp2.chemx.co.in`;
- TCP 443 reachability;
- the Windows Scheduled Task state;
- local Streamlit health at `http://127.0.0.1:8501/_stcore/health`;
- public HTTPS response from `https://erp2.chemx.co.in`.

If it passes, open `https://erp2.chemx.co.in`.

## 12. Upgrade checklist

Before upgrading code on the server:

```powershell
Stop-ScheduledTask -TaskName "ChemX Transaction Documents"
.\scripts\windows\backup_runtime.ps1 -BackupRoot "C:\ChemXBackups"
git pull                              # or re-extract the new ZIP
.\scripts\windows\install_windows.ps1 -PublicUrl "https://erp2.chemx.co.in"
.\.venv\Scripts\python.exe -m unittest discover tests -v
Start-ScheduledTask -TaskName "ChemX Transaction Documents"
.\scripts\windows\health_check.ps1 -CheckPublicUrl
.\scripts\windows\verify_public_access.ps1
```

The test step is new in V9 (63 tests) — it confirms the install is healthy
before you put the app back into rotation.
