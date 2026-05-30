# Windows Setup — Step by Step (no prior knowledge needed)

This is the **complete, click-by-click installation guide** for ChemX
Transaction Documents V9 on Windows Server 2025.

> **You do NOT need to know Python, PowerShell, or Git.** Every step is a
> double-click on a `.bat` file under `scripts\windows\click_to_run\`.

---

## At a glance — the whole process

| # | What you do | How |
|---|---|---|
| 0 | Install Python on the server (one-time) | Download from python.org |
| 0b | Get the code onto the server (one-time) | Git clone OR download ZIP |
| 1 | Install ChemX (venv + deps + DB) | Double-click `1_INSTALL.bat` |
| 2 | Create the first admin user | Double-click `2_CREATE_FIRST_ADMIN.bat` |
| 3 | **Back up the master key (critical)** | Double-click `3_BACKUP_MASTER_KEY.bat` |
| 4 | Test the app starts | Double-click `4_START_APP.bat` |
| 5 | Register 24/7 auto-start | Double-click `5_REGISTER_AUTO_START.bat` |
| 5b | **(Optional) Enable HTTPS** | Double-click `5b_ENABLE_HTTPS.bat` |
| 6 | Register nightly backups | Double-click `6_REGISTER_BACKUPS.bat` |
| 7 | Verify everything works | Double-click `7_CHECK_HEALTH.bat` |

Time to complete: about 20 minutes the first time.

---

## Step 0 — Install Python (one-time, only if it isn't already installed)

1. Sign into the Windows Server as an account that can install software.
2. Open a browser, go to https://www.python.org/downloads/windows/
3. Click **Latest Python 3 Release - Python 3.12.x** (or 3.11.x).
4. Run the installer.
5. **IMPORTANT** — on the first page, tick the box **"Add python.exe to PATH"**
   at the bottom before clicking *Install Now*.
6. Wait for "Setup was successful", then close.
7. Open *Command Prompt* (`Win+R`, type `cmd`, Enter) and type:
   ```
   py --version
   ```
   You should see something like `Python 3.12.5`. If you do — you're done with step 0.

---

## Step 0b — Get the code onto the server (one-time)

Pick **A** (recommended if you'll be updating from GitHub later) **or B**.

### Option A — Git clone (recommended)

1. Install Git for Windows: https://git-scm.com/download/win
   (Default options are fine.)
2. Open *Command Prompt* and run:
   ```
   cd C:\
   git clone https://github.com/nayan1601/chemx-docs-automation.git
   cd chemx-docs-automation
   ```
3. The code is now at `C:\chemx-docs-automation\`.

### Option B — Download ZIP

1. Open the GitHub repo in a browser.
2. Click the green **Code** button, then **Download ZIP**.
3. Extract to `C:\chemx-docs-automation\` (so you have
   `C:\chemx-docs-automation\streamlit_input_form.py`, etc.).

---

## Step 1 — Install (creates virtual env, installs Python deps, sets up DB)

1. Open `C:\chemx-docs-automation\scripts\windows\click_to_run\` in File Explorer.
2. **Right-click `1_INSTALL.bat`** → **Run as administrator**.
3. A black window opens; it will:
   - Find Python.
   - Create a Python virtual environment under `.venv\`.
   - Install all the dependencies (PyMuPDF, Streamlit, bcrypt, pyotp, cryptography, …).
   - Create folders: `output\`, `logs\`, `secrets\`, `master_exports\`.
   - Run `init_database.py` (makes an empty database).
   - Generate the Fernet master key at `secrets\master.key`.
   - Lock down `secrets\` so only Administrators + SYSTEM can read it.
4. When you see **INSTALL COMPLETE**, press any key. **Do NOT skip Step 3.**

---

## Step 2 — Create the first administrator user

1. **Double-click `2_CREATE_FIRST_ADMIN.bat`** (admin rights NOT required).
2. You'll be prompted for:
   - **Username** — e.g. `admin`. Letters, digits, dot, underscore only.
   - **Full name** — e.g. `Nayan Patel`. Shown in the UI.
   - **Password** (typed twice; characters are hidden) —
     must be at least 10 chars and include at least 3 of:
     uppercase, lowercase, digit, symbol.
3. On success, the script will tell you that:
   - A QR code image was saved to `secrets\auth_qr_<username>.png`
   - A backup secret text file was saved to `secrets\auth_secret_<username>.txt`
4. Open the QR image (right-click → *Open with* → *Photos*) and scan it with
   **Microsoft Authenticator**, **Google Authenticator**, or **Authy** on
   your phone. Pick *Add account* → *Scan QR code*.
5. **After it's added in your phone app, DELETE the two files** in
   `secrets\` (`auth_qr_<username>.png` and `auth_secret_<username>.txt`).
   They're only meant for one-time provisioning.

---

## Step 3 — Back up the master key (CRITICAL — do this NOW)

1. **Double-click `3_BACKUP_MASTER_KEY.bat`**.
2. You'll be asked for a backup folder.
   - Best: somewhere off this server.
     Examples: `D:\Backups\ChemX`, `\\fileserver\backups\ChemX`, a USB drive.
   - Acceptable for now: `C:\ChemXMasterKeyBackup`. You can copy it elsewhere later.
3. The script copies `secrets\master.key` with a timestamp suffix
   (e.g. `master.key.20260523_173500`) and verifies the SHA256 hash matches.
4. **Why this matters**: if `secrets\master.key` is ever lost (disk failure,
   accidental delete, OS reinstall, …), every TOTP secret in the database
   becomes unreadable. The only fix would be to wipe every user's 2FA
   enrolment and have every user re-enroll. **Don't be that person — back up the key.**

---

## Step 4 — Smoke test (does the app start?)

1. **Double-click `4_START_APP.bat`**.
2. A black window opens, prints some startup lines, and ends with
   `You can now view your Streamlit app in your browser.`
3. Open a browser on the SAME server and go to: **http://127.0.0.1:8501**
4. You should see the ChemX login card.
5. Sign in with the admin user you created.
   First login will force a password change — pick a new password that meets
   the policy.
6. Enter the 6-digit 2FA code from your authenticator app.
7. You should land in the **Generate** tab. Verify the **Users** and
   **Audit log** tabs appear (they only show for the admin role).
8. Close the black window (or press Ctrl+C inside it) to stop the app.

If you got this far, **the app works**. The rest is making it run 24/7.

---

## Step 5 — Register 24/7 auto-start

1. **Right-click `5_REGISTER_AUTO_START.bat`** → **Run as administrator**.
2. The script creates a Windows Scheduled Task named
   *"ChemX Transaction Documents"* that runs at boot, as SYSTEM, and restarts
   the app if it crashes.
3. To start it right now without rebooting:
   - Open *Task Scheduler* (Win+R, `taskschd.msc`)
   - Find *ChemX Transaction Documents* in the Task Scheduler Library
   - Right-click → *Run*
4. Test by closing your manual `4_START_APP.bat` window (if still open),
   waiting 15 seconds, then opening http://127.0.0.1:8501 — it should still
   serve.

---

## Step 6 — Register nightly backups

1. **Right-click `6_REGISTER_BACKUPS.bat`** → **Run as administrator**.
2. Creates a Scheduled Task that runs every night at **23:30** and backs up:
   - `transaction_docs.db` (the SQLite DB)
   - `secrets\` (including the master key)
   - `logs\` (app + audit logs)
   - `output\` (generated PDFs)
   to `C:\ChemXBackups\<timestamp>\`.
3. Backups older than 30 days are pruned automatically.
4. **At least once per quarter**, copy a full snapshot off this server
   (USB drive, NAS, cloud sync) — the auto-pruning only manages local copies.

---

## Step 5b (optional) — Enable HTTPS (no Caddy, no reverse proxy)

ChemX serves HTTPS itself. You do **not** need Caddy, IIS, or nginx.

**If you only use the app inside the office network**, you can skip this and
use plain HTTP at `http://<server-name>:8501`.

**To enable HTTPS:**

1. **Right-click `5b_ENABLE_HTTPS.bat`** -> **Run as administrator**.
2. Enter your hostname (default `erp2.chemx.co.in`) and, optionally, your
   public IP.
3. It creates a self-signed certificate at `secrets\tls_cert.pem` and
   `secrets\tls_key.pem`.
4. Restart the app (re-run Step 5, or `Restart-ScheduledTask`). It now serves
   **https://erp2.chemx.co.in** on port 443 automatically.

Self-signed certificates show a one-time browser warning. To remove it, install
`secrets\tls_cert.pem` into **Trusted Root Certification Authorities** on each
office PC (double-click the file -> Install Certificate -> Local Machine ->
Trusted Root). Or, if you have a **real certificate** from your domain provider,
copy its cert to `secrets\tls_cert.pem` and its key to `secrets\tls_key.pem`
and skip the self-signed step entirely.

Open the Windows Firewall for the HTTPS port:

```powershell
New-NetFirewallRule -DisplayName "ChemX HTTPS" -Direction Inbound -Action Allow -Protocol TCP -LocalPort 443
```

---

## Step 8 — Verify the public URL works

1. **Double-click `7_CHECK_HEALTH.bat`**.
2. It hits two endpoints:
   - The local Streamlit health probe at `http://127.0.0.1:8501/_stcore/health`
   - The public HTTPS URL at `https://erp2.chemx.co.in`
3. Both should print `OK` lines.
4. If the public URL fails, double-click
   `..\verify_public_access.ps1` (also via PowerShell) for deeper diagnostics —
   it checks DNS, TCP 443, the Scheduled Task state, and the health endpoint.

---

## Day-to-day operation

Once installed, the app is fully self-service from the browser:

- **Add operators**: sign in as admin → **Users** tab → fill the form,
  click *Create / replace user*. Inline QR shows up. Share temp password.
- **Reset a forgotten password**: **Users** tab → pick user → *Reset
  password*. A fresh temp password appears; user must change it on next login.
- **Unlock a locked account**: **Users** tab → pick user → *Unlock*.
- **Review audit log**: **Audit log** tab → filter by event pattern
  (e.g. `login_%`) or by actor.
- **Daily transactions**: operators sign in, use the **Generate** tab.

---

## Updating to a newer version

When a newer V9.x is released:

1. Run **`8_BACKUP_NOW.bat`** to take a fresh backup before changing anything.
2. Stop the Scheduled Task: *Task Scheduler* → *ChemX Transaction Documents*
   → right-click → *End*.
3. From `C:\chemx-docs-automation\`, run `git pull` (if you used Option A in
   Step 0b) **OR** re-extract the new ZIP over the top (Option B).
4. Run **`1_INSTALL.bat`** again. It's idempotent — it'll reuse the venv,
   reinstall any new/updated dependencies, and skip the database init
   because the DB already exists.
5. Run **`9_RUN_TESTS.bat`** — it should print **63 passing** (or however
   many the new release ships).
6. Restart the Scheduled Task: *Task Scheduler* → *ChemX…* → right-click → *Run*.
7. Run **`7_CHECK_HEALTH.bat`** to confirm it's serving.

---

## Troubleshooting

| Symptom | Fix |
|---|---|
| `1_INSTALL.bat` says "No Python found" | Re-install Python with *Add to PATH* ticked, OR pass `-PythonCommand "C:\path\to\python.exe"` to install_windows.ps1 directly. |
| `2_CREATE_FIRST_ADMIN.bat` won't accept password | Password must be ≥10 chars and have at least 3 of: upper / lower / digit / symbol. Try `MyP@ssword2026!`. |
| Browser shows "site can't be reached" on `http://127.0.0.1:8501` | The app isn't running. Either `4_START_APP.bat` ended, or the Scheduled Task is stopped. Restart the task and check `logs\streamlit-service-console.log`. |
| Browser shows the login but 2FA codes never work | Your server's clock is more than ~30 seconds off real time. Sync via `w32tm /resync`. |
| "Locked out" message even with correct password | Wait 1 minute (first lockout tier) and try again. Or sign in as another admin → Users tab → Unlock. |
| Lost the master.key file | If you have any backup copy: drop it back to `secrets\master.key`. If not: `secrets\master.key` will be regenerated on next start, but EVERY user has to be re-created (their TOTP secrets are unreadable). |
| Need to change the public URL | Edit the `-PublicHost` in `run_form_windows.ps1` (and re-run Step 5). If using HTTPS, regenerate the cert for the new hostname with `5b_ENABLE_HTTPS.bat`. |

---

## Where things live

```
C:\chemx-docs-automation\
├── streamlit_input_form.py        ← the web app
├── setup_auth_user.py             ← CLI user creation
├── init_database.py               ← DB initialiser
├── transaction_docs\              ← business logic + auth + crypto modules
├── tests\                         ← 63 unit tests
├── templates_pdf\                 ← locked PDF templates (don't edit)
├── config\                        ← locked field-box map (don't edit)
├── sample_inputs\                 ← example JSON for CLI use
├── deployment\reverse_proxy\      ← IIS and nginx config samples
├── docs\                          ← extra documentation
├── scripts\windows\
│   ├── click_to_run\              ← THE .BAT FILES YOU DOUBLE-CLICK
│   ├── install_windows.ps1
│   ├── create_first_admin.ps1
│   ├── backup_master_key.ps1
│   ├── run_form_windows.ps1
│   ├── run_service_loop.ps1
│   ├── register_startup_task.ps1
│   ├── backup_runtime.ps1
│   ├── register_backup_task.ps1
│   ├── health_check.ps1
│   └── verify_public_access.ps1
├── .venv\                         ← Python virtual env (created by Step 1)
├── secrets\                       ← master.key + auth QRs (LOCKED DOWN)
├── transaction_docs.db            ← SQLite DB (created by Step 1)
├── logs\                          ← app.log, errors.log, audit.jsonl
└── output\                        ← generated dispatch packet PDFs
```

The files in `templates_pdf\`, `config\field_boxes.json`, and the COA /
seller constants in `transaction_docs\config.py` are **locked** — don't
edit them unless you really know the PDF stamping math.


## Port 443 is taken by Windows (RD Gateway / IIS) -> use 8443

On a Windows Server that hosts **Remote Desktop Gateway / RD Web Access** (or
IIS), port 443 is already reserved by the Windows HTTP.sys kernel driver. You
will see it owned by PID 4 (the System process):

```
netstat -ano -p tcp | findstr ":443 "
   TCP    0.0.0.0:443    0.0.0.0:0    LISTENING    4
netsh http show servicestate | findstr /i 443
   HTTPS://*:443/RDWEB/...   HTTPS://+:443/REMOTEDESKTOPGATEWAY/   ...
```

**Do NOT disable RD Gateway / IIS to free 443** -- that is very likely how you
remotely reach this server, and you could lock yourself out.

Instead, run ChemX on a **different HTTPS port -- 8443 is the standard choice**.
The click-to-run steps now default to 8443:

- Step 4 (manual): serves `https://erp2.chemx.co.in:8443`
- Step 5 (auto-start): prompts for the port, default 8443

8443 is a non-privileged port, so it does **not** even require Administrator to
bind. Your app URL becomes:

```
https://erp2.chemx.co.in:8443
```

Open that port in the Windows Firewall (run as Administrator):

```powershell
New-NetFirewallRule -DisplayName "ChemX HTTPS 8443" -Direction Inbound -Action Allow -Protocol TCP -LocalPort 8443
```

If you genuinely need ChemX on bare 443 (no port in the URL), the only clean
way alongside RD Gateway is to put ChemX behind IIS as a reverse-proxied site
on a different hostname binding -- that is advanced and usually not worth it for
an internal tool. 8443 is the pragmatic, reliable choice.
