# Architecture (V9)

## Component overview

```mermaid
flowchart TB
    user[Operator browser]
    proxy[Reverse proxy:<br/>IIS / nginx<br/>HSTS + CSP + X-Frame-Options]
    streamlit[Streamlit app<br/>streamlit_input_form.py<br/>127.0.0.1:8501]

    subgraph backend[transaction_docs package]
        auth[auth.py<br/>bcrypt + pyotp + policy]
        crypto[crypto.py<br/>Fernet + master key]
        validation[validation.py<br/>pydantic models]
        service[service.py<br/>orchestration]
        logic[logic.py<br/>RST, COA, GST]
        pdfgen[pdf_generator.py<br/>PyMuPDF]
        database[database.py<br/>SQLite STRICT + WAL]
        logging[logging_config.py<br/>app/errors/audit]
        config[config.py<br/>locked constants]
        utils[utils.py<br/>format helpers]
    end

    sqlite[(transaction_docs.db<br/>WAL · STRICT<br/>auth_users + audit_events<br/>+ master + transactions)]
    templates[(templates_pdf/*.pdf<br/>locked)]
    boxes[(config/field_boxes.json<br/>locked)]
    output[(output/<br/>generated PDFs)]
    mir[(MIR e-way bill folder<br/>EWAY_BILL_ROOT)]
    masterkey[(secrets/master.key<br/>0o600 · Fernet master)]
    secrets[(secrets/<br/>QR + provisioning · 0o600)]
    logs[(logs/app.log<br/>errors.log<br/>audit.jsonl)]

    user --> proxy --> streamlit
    streamlit --> auth
    streamlit --> service
    auth --> crypto
    auth --> database
    crypto --> masterkey
    service --> validation --> service
    service --> logic --> utils
    service --> pdfgen --> templates
    pdfgen --> boxes
    service --> database
    service --> output
    streamlit --> mir
    auth --> logging --> logs
    service --> logging
    service --> database
    database --> sqlite
```

## Request lifecycle (Generate dispatch packet)

```mermaid
sequenceDiagram
    actor Op as Operator
    participant UI as Streamlit form
    participant Svc as service.generate_transaction
    participant Hyd as hydrate_input_from_database
    participant Val as validation.TransactionInput
    participant Logic as logic.build_transaction
    participant Tmp as tempfile.mkdtemp
    participant PDF as pdf_generator.generate_all
    participant DB as database.insert_transaction
    participant Audit as DB audit_events
    participant Out as output/

    Op->>UI: submit form
    UI->>Svc: generate_transaction(input, actor)
    Svc->>Hyd: resolve party / PO from DB
    Svc->>Val: pydantic validate hydrated dict
    Svc->>Svc: e-way bill containment check
    Svc->>Logic: build full values dict
    Logic-->>Svc: stamp values
    Svc->>DB: invoice_exists?
    DB-->>Svc: false
    Svc->>Tmp: mkdtemp inside output/
    Svc->>PDF: generate_all(values, output_dir=tmp)
    PDF-->>Svc: paths inside tmp
    Svc->>Out: os.replace(tmp/x.pdf -> output/x.pdf)
    Svc->>DB: insert_transaction (UNIQUE invoice_no)
    alt success
        DB-->>Svc: tx_id
        Svc->>Audit: write_audit_event("transaction_generated", actor, payload)
        Svc-->>UI: paths + tx_id
    else IntegrityError
        DB-->>Svc: raise
        Svc->>Tmp: shutil.rmtree (no orphans)
        Svc-->>UI: friendly "invoice just taken" error
    end
```

## Auth flow

```mermaid
sequenceDiagram
    actor Op as Operator
    participant UI as Login card
    participant A as auth module
    participant C as crypto module
    participant DB as auth_users

    Op->>UI: username + password
    UI->>A: authenticate_password
    A->>DB: get_auth_user_by_username
    DB-->>A: row (or None)
    alt locked_until in future
        A-->>UI: None (locked)
    else bad password
        A->>DB: bump_failed_attempts + locked_until
        A-->>UI: None
    else ok
        A-->>UI: user dict; stage = totp
    end

    Op->>UI: 6-digit code
    UI->>A: authenticate_totp
    alt replay (matches last_totp_code within 90s)
        A-->>UI: false
    else
        A->>C: decrypt_str(totp_secret_encrypted)
        C-->>A: plaintext base32
        alt pyotp.verify ok
            A->>DB: record_successful_login (reset counters)
            A-->>UI: true
            UI->>UI: check must_change_password
            alt must_change_password=1
                UI->>Op: force password-change form
            else
                UI->>Op: main app
            end
        else
            A->>DB: bump_failed_attempts
            A-->>UI: false
        end
    end
```

## Where each concern lives

| Concern                          | Module                                  |
|----------------------------------|-----------------------------------------|
| HTML / CSS / UI widgets          | `streamlit_input_form.py`               |
| Login + TOTP + lockout + policy  | `transaction_docs/auth.py`              |
| TOTP encryption at rest          | `transaction_docs/crypto.py`            |
| Typed input validation           | `transaction_docs/validation.py`        |
| SQLite schema + WAL              | `transaction_docs/database.py`          |
| RST, COA, GST math               | `transaction_docs/logic.py`             |
| Orchestration + atomic gen       | `transaction_docs/service.py`           |
| PDF stamping                     | `transaction_docs/pdf_generator.py`     |
| Locked business constants        | `transaction_docs/config.py`            |
| Formatting helpers               | `transaction_docs/utils.py`             |
| App + audit logs                 | `transaction_docs/logging_config.py`    |

## Data at rest

- **`transaction_docs.db`** — SQLite, WAL, STRICT tables.  Contains bcrypt
  password hashes, Fernet-encrypted TOTP secrets, audit-event mirror, and
  the full transaction history.  Filesystem perms are the protection — keep
  it off shared volumes.
- **`secrets/master.key`** — Fernet master key, 0o600.  **Back this up.**
- **`secrets/auth_qr_*.png`** and **`secrets/auth_secret_*.txt`** — created
  by `setup_auth_user.py`, 0o600; delete after the user has scanned/entered
  the secret in their authenticator app.
- **`output/`** — generated PDFs.  Ephemeral but kept until manually cleaned;
  the transactions table holds the canonical paths.
- **`logs/`** — `app.log`, `errors.log`, and the JSON-Lines `audit.jsonl`.
  Rotated; back up `audit.jsonl` (and the `audit_events` table) regularly
  for compliance.

## Data in transit

Streamlit listens on `127.0.0.1:8501` (Windows or Linux).  Public exposure
is via the reverse proxy at `https://erp2.chemx.co.in`.  The proxy handles
TLS, HSTS, CSP, X-Frame-Options, and WebSocket upgrades for Streamlit's
runtime.  The proxy samples are in `deployment/reverse_proxy/`.
