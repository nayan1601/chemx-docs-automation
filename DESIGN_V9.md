# ChemX Transaction Documents — V9 Design

**Status:** Released
**Release date:** 2026-05-23
**Audience:** Developers, operators, and anyone reviewing the system.

V9 is a no-compromises redesign for a **fresh deployment**.  Because no live
data exists, we discarded the additive-migration constraint that shaped V8.1
and rebuilt the foundations correctly from day one.

This document explains *why* V9 looks the way it does.  Operators looking for
"how do I install / upgrade" should read [`README.md`](README.md) and
[`docs/UPGRADE_NOTES.md`](docs/UPGRADE_NOTES.md).

---

## 1. Goals

1. **One canonical schema.** No dual columns for compatibility; ISO datetimes
   stored natively; STRICT-mode SQLite tables; CHECK constraints enforcing
   enums at the database level.
2. **Secrets encrypted at rest.** TOTP secrets are Fernet-encrypted using a
   master key managed by the application.
3. **Typed input boundary.** Pydantic models replace ad-hoc dict validation,
   so every form post is validated before any business logic runs.
4. **Self-service auth UX.** Users change their own passwords; admins manage
   users from the browser; first-login enforces a password change.
5. **Session policy.** Absolute TTL + idle timeout, both configurable.
6. **Queryable audit trail.** The JSON-Lines audit log gets an in-DB mirror so
   compliance review is a SQL query, not a `grep`.
7. **Health observability.** A simple `?health=1` endpoint exposes version,
   user count, and timestamp for monitoring probes.

What we did NOT change: the locked PDF templates, the field-box map, the PDF
stamping arithmetic, the COA randomisation ranges, the RST "49/day ± 7" rule,
or the seller GSTIN.

---

## 2. Schema (`transaction_docs/database.py`)

The schema is written as **one canonical CREATE statement** that runs once on
`init_db()`.  There are no migrations — re-running `init_db()` on an existing
database is a no-op.

Key design choices:

- `STRICT` tables (SQLite 3.37+): integers stay integers, no silent text
  coercion.
- `CHECK(role IN ('admin','operator','viewer'))` and similar enum guards.
- `COLLATE NOCASE` on `username`, `gstin`, `invoice_no`, and similar
  identifiers — case-folded compares are free.
- All datetimes stored as ISO 8601 strings.  No dual-format columns.
- Proper indexes from day one: `tare_datetime`, `invoice_no`, `invoice_date`,
  `party_id`, `created_by`, plus a per-event index on the audit table.
- `audit_events` table mirrors `logs/audit.jsonl`.  The JSON-Lines log is the
  long-term archive; the DB mirror is for SQL queries from the admin UI.

```sql
CREATE TABLE auth_users (
    id                     INTEGER PRIMARY KEY AUTOINCREMENT,
    username               TEXT    NOT NULL UNIQUE COLLATE NOCASE,
    password_hash          TEXT    NOT NULL,
    password_algo          TEXT    NOT NULL DEFAULT 'bcrypt-2b',
    password_changed_at    TEXT    NOT NULL,
    must_change_password   INTEGER NOT NULL DEFAULT 0
                           CHECK(must_change_password IN (0, 1)),
    full_name              TEXT    NOT NULL,
    email                  TEXT,
    role                   TEXT    NOT NULL
                           CHECK(role IN ('admin', 'operator', 'viewer')),
    totp_secret_encrypted  TEXT    NOT NULL,   -- Fernet ciphertext
    is_active              INTEGER NOT NULL DEFAULT 1
                           CHECK(is_active IN (0, 1)),
    failed_attempts        INTEGER NOT NULL DEFAULT 0,
    locked_until           TEXT,
    last_totp_code         TEXT,
    last_totp_at           TEXT,
    last_login_at          TEXT,
    created_at             TEXT    NOT NULL,
    updated_at             TEXT    NOT NULL
) STRICT;
```

`transactions` follows the same shape: every datetime is ISO, every business
value has a `CHECK` where it makes sense.

---

## 3. Secrets at rest (`transaction_docs/crypto.py`)

TOTP secrets are encrypted before insert and decrypted only at verify time.

- Symmetric encryption uses `cryptography.fernet.Fernet` (AES-128-CBC +
  HMAC-SHA-256).
- Master key is 32 random bytes, base64-encoded — `Fernet.generate_key()`.
- Lookup order:
  1. `CHEMX_MASTER_KEY` env var (preferred when a secret manager is wired in).
  2. `secrets/master.key` on disk (auto-created on first run, mode 0600).
- On first generation, a WARNING line is logged: **back this file up**.
  Losing it means every TOTP secret in the DB becomes garbage and every user
  must be re-provisioned.

Passwords stay on bcrypt (cost factor 12) — the industry baseline, well
supported, and the migration cost to Argon2id isn't worth the deploy
complexity for an internal app at this scale.  A `password_algo` column is
stored so a future flag-day migration is one CASE statement away.

---

## 4. Typed input (`transaction_docs/validation.py`)

Every form post is parsed into a `TransactionInput` pydantic model before any
business logic runs.  Field validators reject bad data with friendly,
field-scoped error messages that the UI displays inline.

What gets validated:

- `invoice_no` matches `^GT/\d+$`.
- `vehicle_no` normalises through `normalize_vehicle_for_weight`.
- `company_gstin` matches the structural GSTIN regex.
- `company_state_code` is 1–99, zero-padded to 2 digits.
- `invoice_date`, `tare_datetime`, `customer_po_date` parse against the
  display formats.
- `rate_per_kg` parses as Decimal.
- `gst_percent` is in `[0, 50]`.
- `gross_weight_kg > 0`, `tare_weight_kg > 0`, and the derived `net > 0`.

Two more pydantic models exist for auth flows: `NewUserInput` and
`PasswordChangeInput` (the latter validates the confirm/new match).

---

## 5. Auth flow (`transaction_docs/auth.py`)

V9 keeps the lockout + replay protections from V8.1 and adds:

- **Password policy**: minimum length (default 10, env-tunable), and at least
  three of the four character classes (upper / lower / digit / symbol).
- **Force-password-change** flag honoured by the UI as a hard gate.
- **`make_temp_password()`** that always satisfies the policy — used by the
  admin reset flow so admins don't need to invent passwords.
- **TOTP secret decryption** happens only at verify time; the plaintext
  never leaves the auth module's stack frame.

The lockout tiers are env-configurable per V8.1 (5 → 1 min, 10 → 15 min,
15+ → 1 hour).  Anti-replay window is 90 s.

---

## 6. UI (`streamlit_input_form.py`)

Same look-and-feel as V8.1, with these additions:

- **Force-change blocker**: `must_change_password=1` users see only the
  password-change form until they comply.
- **My account expander** in the sidebar with a self-service password change.
- **Users tab** (admin only): create / disable / unlock / reset password.
  The temporary password generator and QR provisioning are inline.
- **Audit log tab** (admin only): filter the in-DB audit table by event
  pattern and actor; export to CSV.
- **Session policy** enforced on every render: absolute TTL + idle, with a
  ~2 min idle warning banner.
- **Health endpoint**: `?health=1` returns a JSON status blob.

Operator-facing tabs (Generate / Master / Saved / Form rules) are unchanged
in shape.

---

## 7. Operational notes

- **First run** creates `transaction_docs.db`, `logs/`, and
  `secrets/master.key` automatically.  Operator should back up `master.key`
  immediately.
- **No seed data**.  Master tables and auth_users start empty.  The first
  admin is created with `setup_auth_user.py`.
- **Migrations** are not part of V9.  If you later need to add a column,
  add an `_apply_migrations()` function that checks `PRAGMA user_version` and
  bumps it after the change.  Keep the canonical CREATE statements in sync.

---

## 8. Tests

`tests/test_core.py` ships 63 unit tests, organised by area:

- Crypto round-trip + tamper rejection.
- Utils (vehicle, invoice, money, address, GSTIN, ordinals).
- Auth (password policy, hash/verify, TOTP, lockout, unlock, reset, self
  change, temp-password generator).
- Database (fresh state, ISO date lookups, RST regression, audit table).
- Pydantic (GSTIN, invoice prefix, date parsing, GST range, state code).
- GST split (intra-state vs inter-state).

Run with `python -m unittest discover tests -v`.

---

## 9. What's locked

Per the README, these are NOT touched by V9 either:

- `templates_pdf/*.pdf`
- `config/field_boxes.json`
- The PDF stamping arithmetic in `pdf_generator.py`
- COA randomisation ranges and seller constants in `config.py`
- Output filename conventions
- PO/party rule semantics
