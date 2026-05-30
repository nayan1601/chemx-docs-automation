# Upgrade & deployment notes

## Deploying V9 fresh

This is the supported path.  V9 is designed for a clean database.

```bash
# 1. Clone and install
git clone https://github.com/nayan1601/chemx-docs-automation.git
cd chemx-docs-automation
python3 -m venv .venv && source .venv/bin/activate
pip install --upgrade pip
pip install -r requirements.txt

# 2. Initialise (creates DB, logs/, secrets/master.key)
python init_database.py

# 3. Back up the master key BEFORE creating any users
cp secrets/master.key /secure/backup/location/master.key-$(date +%Y%m%d)

# 4. Create the first admin (interactive password prompt)
python setup_auth_user.py --username admin \
    --full-name "Administrator" --role admin --force-change

# 5. Run the form
./run_form.sh
```

On Windows, replace steps 3–5 with:

```powershell
Copy-Item .\secrets\master.key D:\backups\chemx\master.key-$(Get-Date -Format yyyyMMdd)
.\.venv\Scripts\python.exe setup_auth_user.py `
    --username admin --full-name "Administrator" --role admin --force-change
.\scripts\windows\run_form_windows.ps1 -PublicUrl "https://erp2.chemx.co.in" -Port 8501
```

### Hand-off checklist

After step 4 (admin created), do all of this before letting the admin sign in:

- [ ] Master key backed up to a secure off-server location.
- [ ] `secrets/` permissions verified: `ls -la secrets/` should show `0700`
      on the dir and `0600` on files (Linux); on Windows, only the service
      account should have Read/Write.
- [ ] Reverse-proxy config deployed and serving `https://erp2.chemx.co.in`
      with the security headers from `deployment/reverse_proxy/`.
- [ ] Monitoring probe wired to `?health=1`.
- [ ] Daily backup job scheduled for: `transaction_docs.db`,
      `logs/audit.jsonl`, `output/` (whatever your retention policy is).
- [ ] Audit-log review SOP communicated to compliance.

The admin's first sign-in will force a password change (because we passed
`--force-change`).  After that, they can create operators from the Users tab
in the browser — no further CLI access required for routine ops.

---

## Coming from V8.x

V9 is **not** a drop-in upgrade for an existing V8 deployment.  The schema
shape is different (ISO datetimes natively; encrypted TOTP secrets; new
audit table; CHECK constraints), and there is intentionally no in-place
converter.

If you were running V8 in production with real data, the recommended path is:

1. Export V8 master data via the CSV download buttons.
2. Deploy V9 fresh per the instructions above.
3. Re-create users via `setup_auth_user.py` and the Users tab — every user
   must re-provision their authenticator app because the TOTP secrets cannot
   carry across.
4. Re-import master data via the Master tab.
5. Treat V9 as starting fresh; the V8 transaction history stays in the V8
   database as a read-only archive.

Since the brief for V9 was "we haven't started yet", no migration tooling is
shipped.  If you need to import existing master data you can write a small
script using `transaction_docs.database.upsert_party` / `upsert_vehicle` /
`upsert_transporter` / `upsert_po` — those are stable across versions.

---

## Rollback

To roll back from V9 to V8.1 on the same server:

```bash
# Stop the service
sudo systemctl stop chemx-docs    # or Stop-ScheduledTask on Windows

# Restore the previous code
git checkout v8.1.0

# Restore the V8.1 database (V9 schema is incompatible)
cp /secure/backup/transaction_docs.db.pre-v9 transaction_docs.db
rm -rf secrets/master.key   # V8.1 didn't use the master key

# Reinstall the V8.1 deps (V8 didn't require `cryptography`)
pip install -r requirements.txt

# Restart
sudo systemctl start chemx-docs
```

V9 writes data into columns V8 doesn't have, so a V9-written DB cannot be
read by V8.  Always restore from a pre-V9 backup, never try to re-use the
V9 DB with V8 code.
