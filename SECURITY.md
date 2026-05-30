# Security policy

## Reporting a vulnerability

Please **do not** open a public GitHub issue for security-sensitive reports.

Email: **security@chemx.co.in** with the subject line
`[chemx-docs-automation] <one-line summary>`.

Include:

- Which version you tested against (commit hash or `transaction_docs.__version__`).
- Reproduction steps and any proof-of-concept payload.
- The impact you observe (auth bypass, data leak, RCE, DoS, etc.).
- Your name and any handle you want credited in the changelog (optional).

You should receive an acknowledgment within **3 business days** and a
remediation plan within **10 business days** for confirmed reports.

## Supported versions

Only the latest released minor version receives security fixes.  The
production deployment at `https://erp2.chemx.co.in` is expected to be kept
within one minor version of the latest release.

| Version  | Supported          |
|----------|--------------------|
| 8.1.x    | ✅ Active fixes     |
| 8.0.x    | ⚠️ Critical fixes only until 2026-09-01 |
| < 8.0    | ❌ Out of support   |

## What we consider in scope

- Authentication bypass, privilege escalation, session hijack.
- Stored or reflected XSS in the Streamlit UI.
- SQL injection or path traversal against the backend.
- Information disclosure of TOTP secrets, password hashes, audit logs, or
  customer financial data.
- Denial of service against the running server with realistic inputs.
- Cryptographic regressions (weak hash, predictable secrets, replay).

## What we consider out of scope

- Issues that require physical access to the Windows Server, the SQLite DB
  file, or the operator's authenticator device.
- Issues affecting templates_pdf/* and config/field_boxes.json — these are
  intentionally locked content and are managed out-of-band.
- Social-engineering or phishing attacks against ChemX staff.
- Theoretical attacks against bcrypt with cost factor 12 (we follow upstream
  recommendations; if you have a practical attack we want to know).

## Hardening summary as of V8.1

The V8.1 audit pass (see `AUDIT_REPORT.md`) introduced:

- TOTP replay protection (most-recent-code tracking).
- Time-decaying lockout (5 → 1 min, 10 → 15 min, 15+ → 1 hour).
- Constant-time username enumeration mitigation.
- WAL-mode SQLite for concurrent reader safety.
- Atomic PDF generation (temp dir + os.replace + DB commit).
- Admin-only traceback display (production-safe error handling).
- Restrictive perms on `secrets/` (0o700 dir, 0o600 files).
- `getpass`-based password entry in `setup_auth_user.py`.
- Sample reverse-proxy configs ship CSP, HSTS, X-Frame-Options.
