# V8 Auth + Responsive Form Notes (historical)

> **For V9 superseding notes, see [`DESIGN_V9.md`](DESIGN_V9.md) and
> [`docs/UPGRADE_NOTES.md`](docs/UPGRADE_NOTES.md).** Specifically: TOTP
> secrets are now encrypted at rest, passwords have a strength policy,
> there's self-service password change in the UI, admins manage users in
> the Users tab, and an idle-timeout session policy is enforced. The
> notes below describe the original V8 scope and remain accurate for
> what was NOT changed by V8 (PDF templates, stamping logic, etc.).

---

## Scope of V8

Only form UI and login security were changed.

Unchanged:
- PDF templates
- field_boxes.json
- PDF stamping/generation logic
- Weight/DC/Invoice/COA calculation logic
- PO-party linkage service logic

## Authentication

The app uses local SQLite users in `auth_users`.

Login sequence:
1. Username
2. Password
3. Authy / Authenticator TOTP code

Create/reset users from terminal:

```bash
source .venv/bin/activate
python setup_auth_user.py --username admin --full-name "Administrator" --role admin
```

Scan generated QR in Authy.

> **V9 update:** the recommended invocation is
> `python setup_auth_user.py --username admin --full-name "Administrator" --role admin --force-change`
> which sets a temporary password that the user must change on first
> login. See [`SETUP_WINDOWS.md`](SETUP_WINDOWS.md) for the Windows
> click-to-run wrappers.

## Mobile/desktop

The Streamlit form uses responsive CSS:
- desktop keeps wide layout;
- mobile stacks columns;
- larger touch-friendly input height;
- full-width buttons;
- horizontally scrollable tabs.

## Security notes

- Password hashes only; plain passwords are never stored.
- OTP codes are never logged.
- TOTP secret is shown only during setup/reset.
- Use HTTPS/reverse proxy before exposing outside local/VPN network.

> **V9 additions:**
> - TOTP secrets are Fernet-encrypted at rest in the database.
> - Password policy: min 10 chars, ≥3 of 4 character classes.
> - Force-password-change flag honoured as a hard gate at login.
> - Session policy: absolute TTL + idle timeout.
> - In-DB audit table mirrors `logs/audit.jsonl`.
> - Health endpoint at `?health=1` for monitoring probes.
