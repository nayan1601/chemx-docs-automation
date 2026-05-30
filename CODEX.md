# Codex Working Notes

This repository is the **V9** build for ChemX transaction document
automation. See [`DESIGN_V9.md`](DESIGN_V9.md) for the V9 architecture
rationale, and [`CHANGELOG.md`](CHANGELOG.md) for the breaking-change list.

## Do not change without explicit instruction

These are approved and must remain stable unless Nayan explicitly asks for
a template/format correction:

- `templates_pdf/*.pdf`
- `source_filled_templates/*.pdf`
- `config/field_boxes.json`
- `transaction_docs/pdf_generator.py`
- PDF transparent stamping behavior (see `TRANSPARENT_STAMPING_NOTES.md`)
- Weight Slip / Delivery Challan / Invoice / COA calculation rules in
  `transaction_docs/logic.py`
- COA randomisation ranges + seller GSTIN/state in
  `transaction_docs/config.py`
- RST "49/day ± 7" rule
- PO/party rule semantics
- Output filename conventions

## Main app entry points

- Streamlit form: `streamlit_input_form.py`
- CLI generation: `generate_transaction_docs.py`
- Auth user setup: `setup_auth_user.py`
- Database init: `init_database.py`
- Database reset (DEV ONLY): `reset_database.py`
- Preflight: `preflight_check.py`

## V9 entry points (new since V8)

- Encrypted-secrets module: `transaction_docs/crypto.py`
- Pydantic input validation: `transaction_docs/validation.py`
- Unit tests (63 tests): `tests/test_core.py`
- Windows click-to-run wrappers: `scripts/windows/click_to_run/*.bat`
- Newbie Windows guide: `SETUP_WINDOWS.md`
- GitHub publish guide: `PUBLISH_TO_GITHUB.md`

## Current workflow

1. Login with username/password.
2. Verify 2FA using Authy-compatible TOTP.
3. If `must_change_password=1`, the user is forced to set a new password
   (V9 gate). Otherwise they proceed.
4. Select/create party and PO.
5. Enter invoice, weight, transporter, rate/GST data.
6. Generate:
   - Weight Slip
   - Delivery Challan
   - Invoice
   - COA
   - Dispatch packet (merged PDF)
7. Store transaction/master data in SQLite.
8. Store PDFs in `output/`.
9. Audit event written to both `logs/audit.jsonl` and the in-DB
   `audit_events` table.

## PO-party rules (unchanged from V8)

- Existing PO is linked to a party.
- PO dropdown reads last 90 days by default.
- Party-first flow filters PO dropdown to selected party.
- PO-first flow derives party from selected PO.
- If same PO number exists for multiple parties, exact PO selection is
  required.

## Windows Server 2025 production run

The recommended path for newbies is the double-clickable `.bat` files
under `scripts\windows\click_to_run\`. See `SETUP_WINDOWS.md`.

PowerShell equivalent:

```powershell
Set-ExecutionPolicy -ExecutionPolicy RemoteSigned -Scope Process
.\scripts\windows\install_windows.ps1 -PublicUrl "https://erp2.chemx.co.in"
# Back up master.key before creating users:
.\scripts\windows\backup_master_key.ps1
.\scripts\windows\create_first_admin.ps1
.\scripts\windows\run_form_windows.ps1 -PublicUrl "https://erp2.chemx.co.in" -Port 8501
```

Use `scripts\windows\register_startup_task.ps1` for 24x7 startup. It
launches `run_service_loop.ps1`, which restarts Streamlit if it exits.
Use a reverse proxy from `https://erp2.chemx.co.in` to
`http://127.0.0.1:8501` with WebSocket forwarding. See
`docs/WINDOWS_SERVER_2025_DEPLOYMENT.md`.

## Local Ubuntu run

```bash
sudo apt-get update
sudo apt-get install -y python3 python3-venv unzip fonts-dejavu-core
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python preflight_check.py --public-url https://erp2.chemx.co.in --production
python init_database.py

# Back up secrets/master.key NOW to off-host storage.

python setup_auth_user.py --username admin --full-name "Administrator" \
    --role admin --force-change
./run_form.sh
```

## Notes for future changes

- Keep PDFs as locked background templates.
- Do not use browser print or LibreOffice conversion for final output.
- Do not use white boxes behind stamped data.
- Any form/database change should not alter PDF output unless explicitly
  required.
- V9 schema is incompatible with V8 — no in-place migration. If you need
  to import V8 data, export via CSV from V8's Saved data tab and re-import
  using `transaction_docs.database.upsert_party` / etc.
- **`secrets/master.key`** is the Fernet master for TOTP encryption-at-rest.
  Losing it = every user must re-enrol 2FA. Back it up off-server.
