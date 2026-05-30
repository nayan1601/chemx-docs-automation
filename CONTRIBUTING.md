# Contributing

Thanks for working on ChemX Transaction Documents.  This project is a small
internal tool, but it stamps real GST invoices — so the bar for changes is
"don't break stamping, don't leak credentials, don't break the audit trail".

## Dev setup

```bash
git clone https://github.com/nayan1601/chemx-docs-automation.git
cd chemx-docs-automation

# Linux / macOS
python3 -m venv .venv && source .venv/bin/activate
pip install --upgrade pip
pip install -r requirements.txt
pip install -r requirements-dev.txt

# Windows (PowerShell)
py -3.12 -m venv .venv
. .\.venv\Scripts\Activate.ps1
pip install --upgrade pip
pip install -r requirements.txt
pip install -r requirements-dev.txt

python init_database.py
python preflight_check.py
```

Create a local admin user (interactive — the script will prompt twice):

```bash
python setup_auth_user.py --username admin --full-name "Administrator" --role admin
```

Run the form:

```bash
# Linux / macOS
./run_form.sh

# Windows
.\scripts\windows\run_form_windows.ps1
```

For local debugging with full tracebacks in the browser, copy the dev
override over the production config:

```bash
cp .streamlit/config.dev.toml .streamlit/config.toml
```

Never commit that change — production must keep `showErrorDetails=false`.

## Quality gates

Before opening a PR, please run all three:

```bash
# 1. Tests
python -m unittest discover tests -v

# 2. Lint
ruff check --select E,F,W,B,S,I,UP,N,A,C4,SIM,PL,RET,ARG,PTH \
    --exclude output --exclude sample_outputs --exclude visual_verify .

# 3. Security scan
bandit -r transaction_docs streamlit_input_form.py setup_auth_user.py \
    generate_transaction_docs.py preflight_check.py -q

# 4. Dependency audit
pip-audit -r requirements.txt
```

If you change the database schema, add an additive migration in
`transaction_docs/database.py::_migrate_existing_db` and a regression test
in `tests/test_core.py`.  Never write a destructive migration — rollback
must always be a `git revert`.

## What's locked

These files are intentionally NOT touched by this project's code:

- `templates_pdf/*.pdf` — the blank stamping templates.
- `config/field_boxes.json` — the field rectangles, fonts, alignments.
- The PDF stamping arithmetic in `transaction_docs/pdf_generator.py`
  (`_stamp_field`, `_draw_text_lines`, `_fit_font_size`).
- Output filename conventions (`WT_<rst>_<invoice>.pdf`, etc.).
- COA randomization ranges and the seller GSTIN/state constants in
  `transaction_docs/config.py`.

If you need to change any of the above, that's a separate process — open a
discussion first and update the README's "intentionally not touched" list.

## Code style

- 4-space indent, prefer 88-char lines (ruff defaults).
- Public functions get Google-style docstrings (`Args:`, `Returns:`,
  `Raises:`).
- New code must be type-annotated using `from __future__ import annotations`.
- No `from x import *` — explicit imports only.
- For Streamlit code, use the helpers defined at the top of
  `streamlit_input_form.py` rather than inlining widgets that duplicate
  existing behaviour.

## Security touch-points

Anything that affects authentication, audit logging, or the secrets dir
needs sign-off from `security@chemx.co.in` before merge.  This includes:

- changes to `transaction_docs/auth.py`,
- changes to `transaction_docs/logging_config.py::audit`,
- changes to `setup_auth_user.py`,
- changes to the reverse-proxy sample configs.
