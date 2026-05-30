# Repository Structure (V9)

```text
config/                   PDF field box maps (LOCKED)
templates_pdf/            locked blank PDF templates used for live output
                          (CHECKLIST_TEMPLATE.pdf is auto-generated on first run)
source_filled_templates/  filled reference PDFs used to rebuild blank templates
                          if needed (LOCKED — see TRANSPARENT_STAMPING_NOTES.md)
transaction_docs/         core Python package
  ├─ __init__.py            version + package marker
  ├─ auth.py                bcrypt + pyotp + lockout + policy
  ├─ config.py              locked business constants
  ├─ crypto.py              Fernet master key + encrypt/decrypt (V9 NEW)
  ├─ database.py            SQLite STRICT schema + audit_events + WAL
  ├─ logging_config.py      app/errors/audit JSON-Lines logger
  ├─ logic.py               RST sequence, COA, GST math (LOCKED rules)
  ├─ pdf_generator.py       PyMuPDF stamping (LOCKED behaviour)
  ├─ service.py             orchestration: hydrate → validate → stamp → DB
  ├─ utils.py               formatting helpers (Indian numbers, etc.)
  └─ validation.py          pydantic input models (V9 NEW)
tests/                     63 unit tests (V9 NEW)
  ├─ __init__.py
  └─ test_core.py
sample_inputs/             JSON sample transaction input
sample_outputs/            known-good sample PDFs + 300-dpi preview PNGs
output/                    runtime output folder (gitignored except .gitkeep)
logs/                      runtime log folder (gitignored except .gitkeep)
secrets/                   runtime secrets folder (ALWAYS gitignored)
                           contains master.key, QR images, provisioning text
visual_verify/             generated preview PNGs for visual regression checks
scripts/                   utilities + Windows deployment
  ├─ rebuild_blank_templates_text_only.py
  ├─ repo_integrity_check.py
  └─ windows/
      ├─ click_to_run/      double-clickable BATs for newbies (V9 NEW)
      ├─ install_windows.ps1
      ├─ create_first_admin.ps1     (V9 NEW)
      ├─ backup_master_key.ps1      (V9 NEW)
      ├─ run_form_windows.ps1
      ├─ run_service_loop.ps1
      ├─ register_startup_task.ps1
      ├─ backup_runtime.ps1
      ├─ register_backup_task.ps1
      ├─ health_check.ps1
      └─ verify_public_access.ps1
deployment/reverse_proxy/  IIS and Nginx reverse-proxy samples for
                          erp2.chemx.co.in (HSTS, CSP, X-Frame-Options)
docs/                      extended documentation
  ├─ ARCHITECTURE.md         component + sequence diagrams
  ├─ REPOSITORY_STRUCTURE.md this file
  ├─ UPGRADE_NOTES.md        fresh-deploy + V8 → V9 path
  └─ WINDOWS_SERVER_2025_DEPLOYMENT.md  production deployment reference
.github/workflows/         GitHub Actions CI (V9 includes unit tests)
```

## Top-level documentation

| File                              | Purpose                                                  |
|-----------------------------------|----------------------------------------------------------|
| `README.md`                       | Project overview + quick start                           |
| `SETUP_WINDOWS.md`                | Newbie step-by-step Windows guide (V9 NEW)               |
| `PUBLISH_TO_GITHUB.md`            | How to push V9 to your GitHub repo (V9 NEW)              |
| `DESIGN_V9.md`                    | V9 architecture rationale (V9 NEW)                       |
| `CHANGELOG.md`                    | Release-by-release changelog                             |
| `CODEX.md`                        | AI-assistant working notes / what's locked               |
| `SECURITY.md`                     | Disclosure policy + hardening summary                    |
| `CONTRIBUTING.md`                 | Dev setup + lint + test instructions                     |
| `AUTH_AND_MOBILE_NOTES.md`        | Historical V8 auth + responsive notes                    |
| `TEMPLATE_FIX_NOTES_V6.md`        | Historical V6 PDF stamping fixes (LOCKED reference)      |
| `TRANSPARENT_STAMPING_NOTES.md`   | LOCKED PDF stamping rules                                |
| `REPOSITORY_MANIFEST.sha256`      | SHA256 of every committed file (verify integrity)        |

## Runtime files intentionally ignored by Git

```text
.venv/
__pycache__/
*.pyc
*.db, *.db-shm, *.db-wal
output/*.pdf  (except sample_outputs/ reference PDFs)
logs/*.log, logs/*.jsonl
secrets/             (CONTAINS master.key — never commit)
master_exports/
```

## What's locked (LOCKED)

Per CODEX.md, these files/behaviours are not to be modified without explicit
sign-off because changing them changes the printed PDFs:

- `templates_pdf/*.pdf`
- `source_filled_templates/*.pdf`
- `config/field_boxes.json`
- `transaction_docs/pdf_generator.py`
- PDF transparent stamping behaviour (see `TRANSPARENT_STAMPING_NOTES.md`)
- COA randomisation ranges + seller GSTIN/state in `transaction_docs/config.py`
- RST "49/day ± 7" rule
- PO/party rule semantics
- Output filename conventions
