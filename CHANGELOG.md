# Changelog

## V9.5 — Windows-only hardening: no NSSM, no Caddy, configurable e-way folder

### Email / scanned packet
- **Scanned-look generation now defaults ON** (`CHEMX_SCAN_EFFECT_DEFAULT`
  is now `1`). Every dispatch packet now also produces
  `DISPATCH_PACKET_<inv>_SCANNED.pdf`, so the email composer always offers
  "Scanned look (recommended)" as the attachment (it previously only
  appeared if you manually ticked the scanned-look box first). Adds ~3-5s
  per generation; set the env var to `0` to default it off again.
- Verified end-to-end: generate -> composer offers scanned -> the SCANNED
  pdf is the file actually attached to the sent email.

### Deployment simplified (Windows-native, zero external service tools)
- **Removed NSSM entirely.** Auto-start is now a pure Windows Scheduled Task
  (`5_REGISTER_AUTO_START.bat` -> `register_startup_task.ps1` ->
  `run_service_loop.ps1`), which restarts the app if it crashes. No downloads,
  no nssm.cc dependency.
- **Removed Caddy entirely.** HTTPS is now served directly by Streamlit's
  built-in TLS. New `5b_ENABLE_HTTPS.bat` generates a self-signed certificate
  via `scripts/make_self_signed_cert.py` (uses the bundled `cryptography`
  library -- no downloads). Drop in a real cert at `secrets/tls_cert.pem` +
  `secrets/tls_key.pem` to use one instead. Deleted `deployment/nssm/` and
  `deployment/caddy/`.
- Launcher + service loop auto-detect the cert: HTTPS on 443 when present,
  plain HTTP on 8501 otherwise (fine for a trusted office LAN).
- `health_check.ps1` is now TLS-aware and works on Windows PowerShell 5.1
  (handles the missing -SkipCertificateCheck).

### E-way bill folder — configurable, FY-aware
- Default now computes the current Indian financial year automatically:
  `D:\MirReport\<FY>\2 - CHEMX SPECIALITY CHEMICALS\EWAYBILL`
  (rolls over every April). Previously it scanned the entire `D:\MirReport`
  tree, picking up unrelated years/parties.
- **Admin-configurable from the UI** (Users -> Folders settings), stored in the
  database. The path validation in the service layer honours the configured
  folder, so files inside it are accepted and files outside are rejected.

### Master data management (admin)
- Edit, soft-delete (history-preserving), and restore for parties, vehicles,
  transporters, and purchase orders, under "Manage existing entries (admin)" in
  the Master data tab. Soft-deleted entries vanish from dropdowns but remain in
  the database so historical transactions are never broken.

### Tests
- 88 tests total. Added coverage for the e-way folder config + validation, the
  self-signed cert generator, and master-data edit/soft-delete/restore. UI
  rendering verified in-process with Streamlit AppTest (all buttons present).

## V9.3 — One-click email + Zoho integration

### Added
- **One-click email sender** (`transaction_docs/email_sender.py`).  Stdlib SMTP
  only, no new dependencies.  Supports STARTTLS, implicit SSL, and plain SMTP.
  Hard limits (20 recipients, 25 MB attachments, 250-char subject) prevent the
  form from being weaponized as a spam relay.

- **Contacts master** (new `contacts` SQLite table) — Name, email, company,
  role, notes, is_active.  CRUD UI in Master Data tab → Email contacts.

- **Encrypted SMTP credentials** (new `app_config` SQLite table) — SMTP password
  encrypted at rest with AES-256-GCM using the same `secrets/master.key` that
  protects TOTP secrets.  Admin UI in Users tab → Email (SMTP) settings.

- **Zoho-shaped defaults** for ChemX deployment — `smtp.zoho.in`, port 587,
  `info@chemx.co.in` as username/From, `ChemX Speciality Chemicals` as display
  name, `nayan.p@chemx.co.in` as the always-Cc address.

- **Per-row To/Cc recipient picker** in the Generate tab after PDF generation.
  Every active contact gets two checkboxes side-by-side.  Free-form one-off
  recipients can be added without polluting the contacts master.

- **Always-Cc policy** — any address listed in the admin SMTP settings is added
  to the Cc of every outgoing email automatically.  The composer shows a banner
  above the contact list noting which addresses will be auto-Cc'd.

- **Audit trail** — every email send writes to both `logs/audit.jsonl` AND the
  in-DB `audit_events` table (visible in admin Audit log tab) with the
  sender, full To/Cc/Bcc lists, attachment names, and message ID.  Passwords
  are never logged.

- **Test connection** button (Users tab) — verifies SMTP host/port/auth by
  connecting and issuing AUTH+NOOP only; no email is sent.

### Tests
- 7 new tests: contact CRUD, app_config AES-256-GCM roundtrip, email send
  with PDF attachment, BCC privacy preservation, validation rejections
  (invalid emails, missing recipients, missing subject), recipient-count
  limit (20).  Total: 75/75 passing.

## V9.2 — Scanned-look dispatch packet + e-way bill fix

### Fixed
- **E-way bill silently dropped from dispatch packet** — `service.generate_transaction`
  was not passing `eway_bill_file` into `pdf_generator.generate_all`, so the
  selected e-way bill never made it into the merged packet.  Added two regression
  tests (`test_eway_bill_is_merged_into_packet`, `test_eway_bill_non_pdf_rejected`).
- **`EWAY_BILL_EXTENSIONS`** restricted from `{.pdf,.html,.htm,.xml,.json}` to
  `{.pdf}` only — PyMuPDF's `insert_pdf()` only accepts PDFs, so non-PDFs would
  have silently failed to merge regardless.

### Added
- **Scanned-look dispatch packet** (`transaction_docs/scan_effect.py`).  Optional
  per-transaction toggle that rasterizes the merged packet at configurable DPI,
  applies subtle rotation, grayscale, contrast/sharpness boost, and JPEG encoding
  to make it visually indistinguishable from a paper scan.  Produces
  `DISPATCH_PACKET_<inv>_SCANNED.pdf` alongside the vector original.
  - Adds ~3-5 seconds per transaction at 200 DPI
  - Configurable via 4 environment variables (`CHEMX_SCAN_EFFECT_*`)
  - UI checkbox + DPI selector under the e-way bill picker
  - 3 regression tests in `tests/test_core.py::TestScanEffect`

All notable changes to ChemX Transaction Documents are tracked here.
The project follows [SemVer](https://semver.org/): MAJOR.MINOR.PATCH.

---

## [9.0.0] — 2026-05-23

V9 is a **fresh-deploy redesign** intended for a clean database.  Because
there's no existing data to migrate, we discarded the additive-migration
constraint that shaped V8.1 and rebuilt the foundations correctly from day
one.  See [`DESIGN_V9.md`](DESIGN_V9.md) for the full rationale.

### Breaking
- **Database schema is incompatible with V8.x.**  V8 deployments would need
  to migrate datetimes from display form to ISO and add several columns;
  rather than ship a converter for the never-deployed V8, V9 expects an
  empty DB.
- **`transaction_docs/database.py`** no longer keeps display-form date
  columns.  Everything is ISO.
- **TOTP secrets** are now stored as Fernet ciphertexts.  The plaintext
  column from V8 is gone; secrets generated by V8 will not decrypt.
- **No seed data.**  `init_db()` defaults to `seed=False`.  `setup_auth_user.py`
  creates the first user; the Streamlit Master tab creates parties/POs/etc.

### Added (architecture)
- SQLite `STRICT` tables with `CHECK` constraints for enums.
- `COLLATE NOCASE` on identifiers (username, GSTIN, invoice_no, …).
- `cryptography.fernet`-based encryption for TOTP secrets at rest, with
  auto-generated master key in `secrets/master.key` (env-overridable via
  `CHEMX_MASTER_KEY`).
- Pydantic `TransactionInput` / `NewUserInput` / `PasswordChangeInput` models
  for every typed boundary.
- `audit_events` table — every audit event is mirrored from JSON-Lines into
  SQL for queryable review.

### Added (security / policy)
- Password policy: minimum length (default 10, env-tunable) plus at least
  3-of-4 character classes (upper / lower / digit / symbol).
- `must_change_password` honoured at login as a hard gate.
- `admin_reset_password()` flow that always sets the temporary password and
  forces the user to change on next login.
- `make_temp_password()` generator that always satisfies the policy.
- Session policy: absolute TTL + idle timeout with a near-boundary warning.
- Health endpoint `?health=1` for monitoring probes.

### Added (UI)
- **Self-service password change** in the sidebar's "My account" expander.
- **Force-password-change gate** that blocks all other UI until the user
  picks a new password.
- **Users tab** (admin only): create / disable / unlock / reset users; inline
  QR provisioning.
- **Audit log tab** (admin only): filter the in-DB audit table by event
  pattern and actor; CSV export.
- Idle warning banner ~2 min before forced sign-out.

### Added (operations)
- `setup_auth_user.py` gains a `--force-change` flag.
- `init_database.py` prints next-step guidance after running.

### Tests
- 63 unit tests (V8 had 46).  New coverage:
  - Crypto round-trip + tamper rejection.
  - Pydantic validation cases (GSTIN, invoice prefix, date parsing, GST
    range, state code).
  - Self-service password change + same-password rejection.
  - Admin reset sets must-change flag.
  - Audit table write + filter.
  - Temp password generator satisfies policy.

### Kept
Everything locked by the README "intentionally not touched" list stays
unchanged: templates_pdf, field_boxes.json, PDF stamping arithmetic, COA
randomisation ranges, seller GSTIN/state, output filename conventions, RST
rule, PO/party semantics.

---

## [8.1.0] — earlier
- Audit-pass release on top of the V8.0 schema.  See
  `AUDIT_REPORT.md` (V8.1) for the full list of fixes.

## [8.0.0] — earlier
- Initial public V8 release: auth gate, responsive form, Windows-server
  deployment scripts.
