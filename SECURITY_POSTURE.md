# Security Posture & Threat Model

This is an honest, non-marketing account of what this application is and is
not protected against.  Read it before you spend money on "zero trust" or
"post-quantum" add-ons that may not actually fit your risk profile.

## Your threat model

ChemX Transaction Documents is an internal SMB application that:

- Runs on **one** Windows Server inside the company LAN
- Has **single-digit users** — admins, operators, viewers
- Stores **invoice / dispatch / COA data** with ~7-year tax-relevance window
- Sends e-mail through **Zoho SMTP** (or any other provider) when triggered
- Generates PDFs locally; the only outbound network calls are to your SMTP
  provider when you send an email

**Realistic adversaries**, in descending order of likelihood:

1. **Insider misuse** — a disgruntled employee sending fraudulent dispatch
   packets, deleting records, or exfiltrating customer data.
2. **Operational accident** — a backup that gets uploaded to a personal Drive,
   a laptop with `secrets/master.key` getting stolen, a USB stick lost in
   transit.
3. **Credential stuffing / phishing** — an attacker grabs an operator's
   password through a phishing site and tries to log in.
4. **Network attacker on the LAN** — someone on the office Wi-Fi sniffing
   traffic between an operator's browser and the server.
5. **External attacker via the public URL** — someone scanning the internet
   for the public `erp2.chemx.co.in` endpoint.

**Unrealistic adversaries** for an SMB app like this:

- Nation-state actor with custom 0-days (#APT-29).  If they want your invoice
  data they will get it; no amount of code in this repo will stop them.
- Cryptographically Relevant Quantum Computer ("CRQC") in 2026.  None exists
  publicly; nearest credible estimate is 2035–2045.
- An adversary specifically targeting ChemX with HNDL ("harvest now, decrypt
  later") on a 15+ year horizon.  Possible but not credible for invoice data
  with a 7-year retention.

## What we protect against, today

| Adversary | Mitigation | Where |
|---|---|---|
| Insider misuse | Audit log of every privileged action (login, transaction, email, config change); admin-only Users tab; role separation | `audit_events` DB table + `logs/audit.jsonl` |
| Backup leakage | AES-256-GCM at rest for TOTP secrets + SMTP password; Argon2id for passwords | `transaction_docs/crypto.py`, `secrets/master.key` |
| Stolen laptop with master key | **Rotation script** re-encrypts every secret with a new key | `scripts/rotate_master_key.py` |
| Credential stuffing | Argon2id (64MB / 3 iter / 4 threads — OWASP top pick); tiered lockout (5/10/15+ failures); TOTP 2FA required | `transaction_docs/auth.py` |
| Brute-force | Lockout windows: 1min → 15min → 1hr | `transaction_docs/auth.py:_lockout_window` |
| TOTP replay | 90-second anti-replay window | `transaction_docs/auth.py` |
| LAN snooping | TLS 1.2 + 1.3 served directly by Streamlit's built-in HTTPS (self-signed or real cert) | `scripts/make_self_signed_cert.py`, `scripts/windows/run_form_windows.ps1` |
| External scanning | Streamlit XSRF protection; HTTPS via built-in TLS; bind only the ports you need behind the Windows Firewall | Windows Firewall + `run_form_windows.ps1` |
| Stored XSS | All dynamic values HTML-escaped before injection into unsafe HTML | `streamlit_input_form.py` |
| SQL injection | 100% parameterized queries (AST-verified) | `transaction_docs/database.py` |
| Path traversal | `realpath` + `relative_to` containment check on e-way bill paths | `transaction_docs/service.py` |
| Timing attack on login | Dummy hash verification when user not found | `transaction_docs/auth.py` |
| Session theft | Absolute TTL 12h, idle 30min, warning at 28min | `transaction_docs/config.py` |
| CSRF | Streamlit's built-in XSRF protection | `.streamlit/config.toml` |
| Privilege escalation | Backend `create_user()` only reachable from admin-gated UI | `streamlit_input_form.py` |

## "Zero Trust" — what's real, what's theatre

For a single-server Streamlit app, full Zero Trust would mean **mTLS between
every internal component**.  ChemX runs as a **single Streamlit process**
talking over `127.0.0.1` — there is no network attack surface between them.
Adding mTLS would be pure security theatre.

What we **do** implement of the Zero Trust principles:

- **"Never trust, always verify"** — every Streamlit page calls
  `require_login()` which validates the session token before doing anything.
- **"Least privilege"** — three roles (admin / operator / viewer) with
  distinct UI access; the Users tab is admin-only.
- **"Verify explicitly"** — identity comes from the validated session, never
  from network identity (IP, hostname, etc.).
- **"Assume breach"** — every privileged action is in the audit log so a
  compromise can be reconstructed forensically.
- **"Localhost binding"** — Streamlit binds to `127.0.0.1` (Linux:
  `run_form_windows.ps1`).  Streamlit serves HTTPS itself; there is no
  separate reverse proxy to secure.

## Post-quantum: what's actually at risk

The crypto in this app falls into two buckets:

### Symmetric / hash-based — already post-quantum-safe

| Component | Algorithm | Quantum-vulnerable? |
|---|---|---|
| Password hashing | Argon2id (64 MB, 3 iter, 4 threads) | **No** — memory-hard hash, not affected by Shor's algorithm |
| Master key | 256-bit AES-GCM | **No** — Grover halves effective strength to 128 bits, still strong for decades |
| TOTP secret encryption at rest | AES-256-GCM | **No** |
| SMTP password encryption at rest | AES-256-GCM | **No** |
| SQLite DB encryption (if you add LUKS/BitLocker) | AES-256 | **No** |
| TOTP itself | HMAC-SHA1 (RFC 6238) | **No** |
| Session-token derivation | SHA-256 | **No** |

**None of this needs to change for post-quantum.**

### Asymmetric — quantum-vulnerable, addressed at the TLS layer

| Component | Algorithm | Quantum-vulnerable? | Mitigation |
|---|---|---|---|
| TLS 1.3 handshake (browser ↔ Streamlit) | X25519 ECDH key exchange | **Yes** — Shor's algorithm | Acceptable for 7-year invoice data; Python's TLS stack will gain PQ hybrids as OpenSSL ships them |
| TLS server certificate | RSA-2048 or ECDSA P-256 | **Yes** — Shor's algorithm | Acceptable risk; rotated yearly by Let's Encrypt; no PQ certificate CA exists in 2026 |
| GitHub release signature verification | RSA / Ed25519 | **Yes** | Verified by SHA-256 checksum of the binary, not the signature alone |

### Why this is enough for ChemX

The **only** quantum-vulnerable data path is the TLS session between an
operator's browser and the Streamlit HTTPS port.  HNDL ("harvest now, decrypt later") would
require:

1. An attacker physically sitting on the network between the operator and
   `erp2.chemx.co.in` **right now**, recording every byte of TLS traffic.
2. Storing that traffic securely for 15–20 years.
3. A CRQC capable of breaking X25519 (or whatever the TLS handshake used)
   by 2040+.
4. The recorded invoice data still being commercially sensitive at that
   point — but invoice data has a 7-year tax-relevance window.

For ChemX specifically this is **not a credible threat**, and even if it
were, invoice data's commercial sensitivity expires long before any CRQC arrives.

### What we do not pretend to add

- "Post-quantum encryption at rest" — AES-256-GCM is already post-quantum
  safe.  Slapping ML-KEM on top would be theatre and would break key
  management.
- "Post-quantum digital signatures" for documents — the dispatch packets are
  not legally signed in any quantum sense today; this would be adding a
  feature, not hardening one.
- "Post-quantum password hashing" — Argon2id is fine.

## Key rotation

Rotate the master key when:

- You suspect `secrets/master.key` was leaked (laptop stolen, backup copied
  to personal cloud, contractor offboarded).
- Quarterly or annually as a routine hygiene measure.
- After a compliance audit.

```bash
# Dry run first — shows what will be rotated
python scripts/rotate_master_key.py

# Real rotation (writes new key, re-encrypts every secret atomically)
python scripts/rotate_master_key.py --confirm
```

The script:

1. SQLite-backs-up the DB to `transaction_docs.db.preROT-YYYYMMDDHHMMSS`.
2. Decrypts every `v2:` ciphertext (TOTP secrets, SMTP password) with the
   old key.
3. Generates a fresh 256-bit master key.
4. Re-encrypts every secret with the new key, atomically.
5. Verifies that every secret decrypts correctly with the new key.
6. Writes an audit event (`master_key_rotated`).

If any step fails the script rolls back to the previous state.

## What you actually need to do as the operator

For ChemX specifically:

1. **Enable HTTPS** with `scripts\make_self_signed_cert.py` (or a real cert).
   Streamlit serves TLS directly — no reverse proxy to maintain.
2. **Off-site backup `secrets/master.key`** — to a different physical
   location than the server.  USB stick in a fire-safe is fine.
3. **Rotate the master key once a year**, or immediately after any incident
   that may have exposed it.
4. **Review the audit log monthly** — admin tab → Audit log.  Look for
   `smtp_config_updated`, `master_key_rotated`, `auth_user_created`,
   `auth_user_password_reset_by_admin` events you didn't make.
5. **Use 2FA** on Zoho itself, not just on this app — Zoho App Passwords are
   a separate credential that can be revoked individually if leaked.
6. **Keep the OS patched.**  This is the single highest-impact thing you can
   do.  Most breaches of SMB apps come through unpatched Windows / OpenSSL,
   not through application crypto.

This document is short on purpose: anything not in it is either not a
credible threat or already mitigated above.
