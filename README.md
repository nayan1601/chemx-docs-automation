# ChemX Transaction Documents

[![Tests](https://img.shields.io/badge/tests-63%20passing-brightgreen)](tests/)
[![Version](https://img.shields.io/badge/version-9.0.0-blue)](CHANGELOG.md)
[![Design](https://img.shields.io/badge/design-V9%20fresh--deploy-success)](DESIGN_V9.md)

A small Streamlit + SQLite + PyMuPDF system that stamps ChemX dispatch
documents (Weight Slip, Delivery Challan, Invoice, COA) and combines them
into a single dispatch packet PDF — fronted by username/password + TOTP 2FA.

Production target: Windows Server 2025 at `https://erp2.chemx.co.in`.
Dev target: Ubuntu 22.04 / 24.04.

> **New to this project? Start here:**
> - **Installing on Windows?** → [`SETUP_WINDOWS.md`](SETUP_WINDOWS.md) — step-by-step
>   with double-clickable `.bat` files.
> - **Pushing V9 to your GitHub repo?** → [`PUBLISH_TO_GITHUB.md`](PUBLISH_TO_GITHUB.md).
> - **Why V9 looks the way it does?** → [`DESIGN_V9.md`](DESIGN_V9.md).

---

## Contents
- [What's new in V9](#whats-new-in-v9)
- [Quick start (fresh deploy)](#quick-start-fresh-deploy)
- [Windows Server 2025 production setup](#windows-server-2025-production-setup)
- [Architecture](#architecture)
- [Environment variables](#environment-variables)
- [Security](#security)
- [Health check](#health-check)
- [Testing & quality gates](#testing--quality-gates)
- [What is intentionally not touched](#what-is-intentionally-not-touched)
- [Documentation index](#documentation-index)

---

## What's new in V9

V9 is a fresh-deploy redesign — no migration constraints, designed to be
correct from day one.  See [`DESIGN_V9.md`](DESIGN_V9.md) for the full story.

- **One canonical schema** — SQLite `STRICT` tables, `CHECK` constraints
  enforcing enums (role / is_active / weights), `COLLATE NOCASE` on
  identifiers, ISO datetimes stored natively (no dual-column hack), proper
  indexes from day one.
- **TOTP secrets encrypted at rest** with Fernet (AES-128-CBC + HMAC-SHA-256).
  Master key auto-generated to `secrets/master.key` (0600); can be overridden
  via `CHEMX_MASTER_KEY` env var for secret-manager integration.
- **Typed input** — pydantic models validate every form post with friendly
  field-level error messages (GSTIN structure, invoice prefix, date parsing,
  GST range, state code, etc.).
- **Self-service password change** in the sidebar.
- **Admin user management** (admin role only) — create / disable / unlock /
  reset users from the browser, with QR provisioning inline.  No SSH for
  routine ops.
- **Force-password-change** flag honoured at login as a hard gate.
- **Session policy** — absolute TTL + idle timeout (default 12 h / 30 min),
  both env-tunable, with an idle warning before sign-out.
- **In-DB audit table** — every event also lands in a queryable SQL table;
  admins can filter by event pattern and actor from the Audit log tab.
- **Health endpoint** — `?health=1` returns a JSON status blob for monitoring
  probes.
- **63 unit tests** including crypto round-trip + tamper rejection, pydantic
  validation cases, the RST regression, and self-service password change.

---

## Quick start (fresh deploy)

```bash
git clone https://github.com/nayan1601/chemx-docs-automation.git
cd chemx-docs-automation

# Linux / macOS
python3 -m venv .venv && source .venv/bin/activate
pip install --upgrade pip
pip install -r requirements.txt
python init_database.py
python preflight_check.py

# Create the first admin user (interactive; you'll be prompted for password
# twice).  --force-change marks the password as temporary so the user is
# required to change it on first sign-in.
python setup_auth_user.py \
    --username admin --full-name "Administrator" --role admin --force-change

# Open the QR file under secrets/ in your authenticator app, then start
# the form on http://localhost:8501
./run_form.sh
```

**Critical first-run step:** back up `secrets/master.key`.  Losing it makes
every TOTP secret in the database unrecoverable.

---

## Windows Server 2025 production setup

```powershell
Set-ExecutionPolicy -ExecutionPolicy RemoteSigned -Scope Process

# 1. Install Python venv + deps and run preflight.
.\scripts\windows\install_windows.ps1 -PublicUrl "https://erp2.chemx.co.in"

# 2. Create the first admin (will prompt for the password).
.\.venv\Scripts\python.exe setup_auth_user.py `
    --username admin --full-name "Administrator" --role admin --force-change

# 3. BACK UP the master key file before doing anything else.
Copy-Item .\secrets\master.key D:\backups\chemx\master.key-$(Get-Date -Format yyyyMMdd)

# 4. Start the Streamlit form manually for a smoke test.
.\scripts\windows\run_form_windows.ps1 -PublicUrl "https://erp2.chemx.co.in" -Port 8501

# 5. Register the 24x7 startup task.
.\scripts\windows\register_startup_task.ps1 -PublicUrl "https://erp2.chemx.co.in" -Port 8501
Start-ScheduledTask -TaskName "ChemX Transaction Documents"

# 6. Verify health.
.\scripts\windows\health_check.ps1 -CheckPublicUrl
.\scripts\windows\verify_public_access.ps1
```

Reverse-proxy samples for IIS+ARR and nginx-for-Windows live in
`deployment/reverse_proxy/`.  They include the standard browser security
headers (HSTS, CSP, X-Frame-Options, etc.).

---

## Architecture

See [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) for full component +
sequence diagrams.  Short version:

| Layer                | Module                                  | Responsibility                                  |
|----------------------|-----------------------------------------|-------------------------------------------------|
| UI                   | `streamlit_input_form.py`               | Auth, forms, KPIs, previews, admin tabs, health |
| Auth                 | `transaction_docs/auth.py`              | bcrypt + pyotp + lockout + replay + policy      |
| Secrets at rest      | `transaction_docs/crypto.py`            | Fernet encryption with master-key management    |
| Input validation     | `transaction_docs/validation.py`        | Pydantic models for every form post             |
| Orchestration        | `transaction_docs/service.py`           | Hydrate → validate → atomic PDF gen → DB        |
| Business logic       | `transaction_docs/logic.py`             | RST sequence, COA, GST math                     |
| PDF stamping         | `transaction_docs/pdf_generator.py`     | PyMuPDF + locked templates + field-box map      |
| Persistence          | `transaction_docs/database.py`          | SQLite STRICT, WAL, audit table                 |
| Locked constants     | `transaction_docs/config.py`            | Seller GSTIN, COA ranges, RST rule, paths       |
| Formatting helpers   | `transaction_docs/utils.py`             | Indian numbers, vehicle/invoice rules, ISO      |
| Logs + audit         | `transaction_docs/logging_config.py`    | `app.log`, `errors.log`, `audit.jsonl`          |

---

## Environment variables

All optional.  Set in your `.env`, scheduled-task env, or shell profile.

| Variable                       | Default                  | Purpose                                                   |
|--------------------------------|--------------------------|-----------------------------------------------------------|
| `CHEMX_MASTER_KEY`             | (file)                   | Fernet master key (base64).  Overrides `secrets/master.key`. |
| `DOC_APP_2FA_ISSUER`           | `ChemX Transaction Docs` | Issuer label shown in the authenticator app.              |
| `CHEMX_MIN_PASSWORD_LEN`       | `10`                     | Minimum password length enforced at hash time.            |
| `CHEMX_SESSION_TTL_SECS`       | `43200` (12 h)           | Absolute session lifetime.                                |
| `CHEMX_SESSION_IDLE_SECS`      | `1800` (30 min)          | Idle timeout — kills session after this much inactivity.  |
| `CHEMX_SESSION_IDLE_WARN_SECS` | `120`                    | Warn this many seconds before idle timeout.               |
| `DOC_APP_PUBLIC_URL`           | (unset)                  | Used by `preflight_check.py` to verify DNS.               |
| `CHEMX_EWAY_BILL_DIR`          | platform-specific        | Folder MIR writes e-way bills into.                       |
| `CHEMX_EWAY_SCAN_LIMIT`        | `500`                    | Max e-way files shown in the dropdown.                    |
| `CHEMX_LOCKOUT_T1_FAILS`       | `5`                      | First lockout tier — fail count.                          |
| `CHEMX_LOCKOUT_T1_SECS`        | `60`                     | First lockout tier — cooldown seconds.                    |
| `CHEMX_LOCKOUT_T2_FAILS`       | `10`                     | Second lockout tier — fail count.                         |
| `CHEMX_LOCKOUT_T2_SECS`        | `900`                    | Second lockout tier — cooldown seconds.                   |
| `CHEMX_LOCKOUT_T3_FAILS`       | `15`                     | Third lockout tier — fail count.                          |
| `CHEMX_LOCKOUT_T3_SECS`        | `3600`                   | Third lockout tier — cooldown seconds.                    |
| `CHEMX_TOTP_REPLAY_WINDOW_S`   | `90`                     | Anti-replay window for accepted TOTP codes.               |

---

## Security

See [`SECURITY.md`](SECURITY.md) for the disclosure policy.  V9 highlights:

- Passwords: bcrypt cost factor 12 + a minimum-strength policy.
- TOTP secrets: encrypted at rest with Fernet.
- 2FA: anti-replay window blocks single-use code reuse for 90 seconds.
- Time-decaying lockout — accounts unlock automatically.
- Session policy: absolute TTL + idle timeout, both env-tunable.
- Force-password-change on first login and after admin reset.
- Reverse-proxy samples ship HSTS, CSP, X-Frame-Options, X-Content-Type-Options,
  Referrer-Policy.

---

## Health check

`https://erp2.chemx.co.in/?health=1` returns a JSON blob:

```json
{
  "status": "ok",
  "version": "9.0.0",
  "users": 3,
  "ts": "2026-05-23T10:30:00+00:00"
}
```

Wire this into your monitoring (Site24x7, UptimeRobot, etc.).  The response
is unauthenticated by design — it contains no PII and no session info.

---

## Testing & quality gates

```bash
# 1. Unit tests (63 tests; covers crypto, pydantic, RST regression, auth)
python -m unittest discover tests -v

# 2. Strict lint
ruff check --select E,F,W,B,S,I,UP,N,A,C4,SIM,PL,RET,ARG,PTH \
    --exclude output --exclude sample_outputs --exclude visual_verify .

# 3. Security static scan
bandit -r transaction_docs streamlit_input_form.py setup_auth_user.py \
    generate_transaction_docs.py preflight_check.py -q

# 4. Dependency CVE audit
pip-audit -r requirements.txt
```

Install dev tools with `pip install -r requirements-dev.txt`.

---

## What is intentionally not touched

- `templates_pdf/*.pdf` — locked PDF templates.
- `config/field_boxes.json` — coordinate / font / alignment map.
- PDF stamping arithmetic in `transaction_docs/pdf_generator.py`.
- COA randomization ranges & seller GSTIN/state in `transaction_docs/config.py`.
- Output filename conventions.
- The RST "49/day ± 7" rule.
- The PO/party rule semantics.

---

## Documentation index

| Document                                                | Purpose                                                 |
|---------------------------------------------------------|---------------------------------------------------------|
| [`DESIGN_V9.md`](DESIGN_V9.md)                          | Why V9 looks the way it does.                           |
| [`SETUP_WINDOWS.md`](SETUP_WINDOWS.md)                  | Newbie step-by-step Windows install (with `.bat` files).|
| [`PUBLISH_TO_GITHUB.md`](PUBLISH_TO_GITHUB.md)          | Push V9 into your GitHub repo.                          |
| [`CHANGELOG.md`](CHANGELOG.md)                          | Release-by-release changelog.                           |
| [`CODEX.md`](CODEX.md)                                  | AI-assistant working notes; what's locked.              |
| [`SECURITY.md`](SECURITY.md)                            | Disclosure policy, hardening summary.                   |
| [`CONTRIBUTING.md`](CONTRIBUTING.md)                    | Dev setup, lint, tests, what's locked.                  |
| [`AUTH_AND_MOBILE_NOTES.md`](AUTH_AND_MOBILE_NOTES.md)  | Historical V8 auth + responsive UI notes.               |
| [`TEMPLATE_FIX_NOTES_V6.md`](TEMPLATE_FIX_NOTES_V6.md)  | Historical V6 PDF stamping fixes (LOCKED reference).    |
| [`TRANSPARENT_STAMPING_NOTES.md`](TRANSPARENT_STAMPING_NOTES.md) | LOCKED PDF stamping rules.                      |
| [`docs/REPOSITORY_STRUCTURE.md`](docs/REPOSITORY_STRUCTURE.md) | Directory layout (V9-updated).                 |
| [`docs/WINDOWS_SERVER_2025_DEPLOYMENT.md`](docs/WINDOWS_SERVER_2025_DEPLOYMENT.md) | Production deployment reference. |
| [`docs/UPGRADE_NOTES.md`](docs/UPGRADE_NOTES.md)        | Fresh-deploy + V8 → V9 path.                            |
| [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md)          | Component + sequence diagrams.                          |
| `REPOSITORY_MANIFEST.sha256`                            | SHA256 of every committed file for integrity.           |

## E-way bill folder

The form scans `D:\MirReport` recursively for PDF e-way bills.  Place your
MIR-exported e-way bills anywhere under that root — typically:

```
D:\MirReport\2026-2027\2 - CHEMX SPECIALITY CHEMICALS\EWAYBILL\
```

**Only `.pdf` e-way bills can be merged into the dispatch packet.**  If you
have an HTML or XML e-way bill from the MIR portal, open it in your browser
and **Print → Save as PDF** first, then drop the PDF into the folder above.

Override the root with the `CHEMX_EWAY_BILL_DIR` environment variable.

