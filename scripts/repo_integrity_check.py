"""Verify that every required V9 repository file is present.

Used by CI (.github/workflows/python-smoke.yml) and by operators after a
manual file-by-file copy. Adds new V9 files (crypto.py, validation.py,
SETUP_WINDOWS.md, click-to-run BATs, tests) to the V8 baseline.
"""

from pathlib import Path
import sys

REQUIRED = [
    # Top-level docs.
    'README.md',
    'ZEPTOMAIL_SETUP.md',
    'CODEX.md',
    'CHANGELOG.md',
    'DESIGN_V9.md',
    'SETUP_WINDOWS.md',
    'PUBLISH_TO_GITHUB.md',
    'SECURITY.md',
    'CONTRIBUTING.md',
    'AUTH_AND_MOBILE_NOTES.md',
    'TEMPLATE_FIX_NOTES_V6.md',
    'TRANSPARENT_STAMPING_NOTES.md',

    # Configs.
    'requirements.txt',
    'requirements-dev.txt',
    '.streamlit/config.toml',
    '.streamlit/config.dev.toml',
    '.gitignore',

    # docs/.
    'docs/ARCHITECTURE.md',
    'docs/UPGRADE_NOTES.md',
    'docs/REPOSITORY_STRUCTURE.md',
    'docs/WINDOWS_SERVER_2025_DEPLOYMENT.md',

    # Deployment reverse-proxy samples.
    'deployment/reverse_proxy/nginx_erp2.conf',
    'deployment/reverse_proxy/iis_web.config',

    # Entry-point scripts at root.
    'streamlit_input_form.py',
    'setup_auth_user.py',
    'init_database.py',
    'reset_database.py',
    'generate_transaction_docs.py',
    'preflight_check.py',
    'list_dropdown_values.py',
    'render_output_previews.py',
    'run_cli_sample.sh',
    'run_form.sh',
    'install_ubuntu.sh',

    # Locked PDF assets.
    'config/field_boxes.json',
    'templates_pdf/WT_TEMPLATE.pdf',
    'templates_pdf/DC_TEMPLATE.pdf',
    'templates_pdf/INVOICE_TEMPLATE.pdf',
    'templates_pdf/COA_TEMPLATE.pdf',
    'templates_pdf/MSDS_TEMPLATE.pdf',
    'source_filled_templates/WT_FILLED_REFERENCE.pdf',
    'source_filled_templates/DC_FILLED_REFERENCE.pdf',
    'source_filled_templates/INVOICE_FILLED_REFERENCE.pdf',
    'source_filled_templates/COA_FILLED_REFERENCE.pdf',
    'source_filled_templates/CHECKLIST.pdf',

    # Sample input / outputs.
    'sample_inputs/full_transaction_input.json',
    'sample_outputs/pdfs/COA_GT-001030.pdf',
    'sample_outputs/pdfs/DC_251030_GT-001030.pdf',
    'sample_outputs/pdfs/INV_GT-001030.pdf',
    'sample_outputs/pdfs/WT_36796_GT-001030.pdf',

    # transaction_docs package.
    'transaction_docs/__init__.py',
    'transaction_docs/auth.py',
    'transaction_docs/config.py',
    'transaction_docs/crypto.py',
    'transaction_docs/database.py',
    'transaction_docs/logging_config.py',
    'transaction_docs/logic.py',
    'transaction_docs/pdf_generator.py',
    'transaction_docs/service.py',
    'transaction_docs/utils.py',
    'transaction_docs/email_sender.py',
    'transaction_docs/scan_effect.py',
    'transaction_docs/validation.py',

    # Tests.
    'tests/__init__.py',
    'tests/test_core.py',

    # Windows scripts.
    'scripts/repo_integrity_check.py',
    'scripts/rotate_master_key.py',
    'scripts/make_self_signed_cert.py',
    'scripts/rebuild_blank_templates_text_only.py',
    'scripts/windows/install_windows.ps1',
    'scripts/windows/create_first_admin.ps1',
    'scripts/windows/backup_master_key.ps1',
    'scripts/windows/run_form_windows.ps1',
    'scripts/windows/run_service_loop.ps1',
    'scripts/windows/register_startup_task.ps1',
    'scripts/windows/backup_runtime.ps1',
    'scripts/windows/register_backup_task.ps1',
    'scripts/windows/health_check.ps1',
    'scripts/windows/verify_public_access.ps1',

    # Click-to-run wrappers.
    'scripts/windows/click_to_run/1_INSTALL.bat',
    'scripts/windows/click_to_run/2_CREATE_FIRST_ADMIN.bat',
    'scripts/windows/click_to_run/3_BACKUP_MASTER_KEY.bat',
    'scripts/windows/click_to_run/4_START_APP.bat',
    'scripts/windows/click_to_run/5_REGISTER_AUTO_START.bat',
    'scripts/windows/click_to_run/5b_ENABLE_HTTPS.bat',
    'scripts/windows/click_to_run/6_REGISTER_BACKUPS.bat',
    'scripts/windows/click_to_run/7_CHECK_HEALTH.bat',
    'scripts/windows/click_to_run/8_BACKUP_NOW.bat',
    'scripts/windows/click_to_run/9_RUN_TESTS.bat',

    # CI.
    '.github/workflows/python-smoke.yml',
    # V9.1 security additions
    'SECURITY_HARDENING.md',
    'deployment/monitoring/deep_health_check.ps1',
    'deployment/monitoring/register_health_monitor_task.ps1',
    'scripts/windows/backup_cloud.ps1',
    'scripts/windows/click_to_run/7b_DEEP_HEALTH_CHECK.bat',
]

missing = [p for p in REQUIRED if not Path(p).exists()]
if missing:
    sys.stderr.write('Missing required repository files:\n')
    for p in missing:
        sys.stderr.write(f'  - {p}\n')
    raise SystemExit(1)
print(f'PASS: {len(REQUIRED)} required repository files are present.')
