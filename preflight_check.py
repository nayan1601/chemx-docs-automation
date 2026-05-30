from __future__ import annotations

import argparse
import importlib.metadata as metadata
import importlib.util
import json
import os
import platform
import socket
import sys
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.parse import urlparse

from transaction_docs.config import BASE_DIR, TEMPLATE_DIR, FIELD_BOXES_PATH, OUTPUT_DIR, LOG_DIR, DB_PATH
from transaction_docs.database import init_db, connect
from transaction_docs.logging_config import setup_logging

REQUIRED_TEMPLATES = ["WT_TEMPLATE.pdf", "DC_TEMPLATE.pdf", "INVOICE_TEMPLATE.pdf", "COA_TEMPLATE.pdf"]
REQUIRED_SUPPORT_FILES = [
    Path(".streamlit/config.toml"),
    Path("scripts/windows/install_windows.ps1"),
    Path("scripts/windows/run_form_windows.ps1"),
    Path("scripts/windows/run_service_loop.ps1"),
    Path("scripts/windows/register_startup_task.ps1"),
    Path("scripts/windows/health_check.ps1"),
    Path("scripts/windows/backup_runtime.ps1"),
    Path("scripts/windows/register_backup_task.ps1"),
    Path("scripts/windows/verify_public_access.ps1"),
    Path("deployment/reverse_proxy/iis_web.config"),
    Path("deployment/reverse_proxy/nginx_erp2.conf"),
    Path("docs/WINDOWS_SERVER_2025_DEPLOYMENT.md"),
]
REQUIRED_DISTRIBUTIONS = {
    "PyMuPDF": "fitz",
    "streamlit": "streamlit",
    "pydantic": "pydantic",
    "pandas": "pandas",
    "pyotp": "pyotp",
    "bcrypt": "bcrypt",
    "qrcode": "qrcode",
}
REQUIRED_FIELD_DOCS = {"wt", "dc", "invoice", "coa"}
REQUIRED_TABLES = {"auth_users", "parties", "vehicles", "transporters", "purchase_orders", "transactions"}
REQUIRED_TRANSACTION_COLUMNS = {
    "invoice_no", "invoice_date", "challan_no", "rst_no", "party_id", "vehicle_id", "transporter_id",
    "po_id", "gross_weight_kg", "tare_weight_kg", "net_weight_kg", "gross_datetime", "tare_datetime",
    "dc_date", "dc_time", "rate_per_kg", "gst_percent", "taxable_value", "cgst_amount", "sgst_amount",
    "igst_amount", "grand_total", "output_wt_pdf", "output_dc_pdf", "output_invoice_pdf", "output_coa_pdf",
}


def _ok(message: str) -> None:
    print(f"OK   {message}")


def _warn(message: str) -> None:
    print(f"WARN {message}")


def _fail(errors: list[str], message: str) -> None:
    errors.append(message)
    print(f"FAIL {message}")


def _check_python(errors: list[str]) -> None:
    version = sys.version_info
    if version < (3, 10):
        _fail(errors, f"Python 3.10+ required; found {platform.python_version()}")
    else:
        _ok(f"Python {platform.python_version()} on {platform.system()} {platform.release()}")
    if platform.system() == "Windows":
        _ok("Windows detected; pathlib-based paths and bundled PDF rendering are supported")


def _check_packages(errors: list[str]) -> None:
    for distribution, module_name in REQUIRED_DISTRIBUTIONS.items():
        module_spec = importlib.util.find_spec(module_name)
        if module_spec is None:
            _fail(errors, f"Missing Python module '{module_name}' from requirement '{distribution}'. Run: pip install -r requirements.txt")
            continue
        try:
            version = metadata.version(distribution)
        except metadata.PackageNotFoundError:
            version = "installed"
        _ok(f"Requirement {distribution} available ({module_name}, {version})")


def _check_folder(path: Path, name: str, errors: list[str], create: bool = False, writable: bool = False) -> None:
    if create:
        path.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        _fail(errors, f"Missing {name} folder: {path}")
        return
    if not path.is_dir():
        _fail(errors, f"{name} path is not a folder: {path}")
        return
    _ok(f"{name} folder: {path}")
    if writable:
        probe_path = None
        try:
            with NamedTemporaryFile("w", dir=path, delete=False, encoding="utf-8") as probe:
                probe.write("ok")
                probe_path = Path(probe.name)
            probe_path.unlink(missing_ok=True)
            _ok(f"{name} folder is writable")
        except OSError as exc:
            _fail(errors, f"{name} folder is not writable: {path} ({exc})")


def _check_files_and_folders(errors: list[str]) -> None:
    _check_folder(BASE_DIR, "repository", errors)
    _check_folder(TEMPLATE_DIR, "PDF template", errors)
    _check_folder(FIELD_BOXES_PATH.parent, "config", errors)
    _check_folder(OUTPUT_DIR, "output", errors, create=True, writable=True)
    _check_folder(LOG_DIR, "logs", errors, create=True, writable=True)
    _check_folder(BASE_DIR / "master_exports", "master export", errors, create=True, writable=True)
    if not FIELD_BOXES_PATH.exists():
        _fail(errors, f"Missing field box config: {FIELD_BOXES_PATH}")
    else:
        _ok(f"field box config: {FIELD_BOXES_PATH}")
    for rel_path in REQUIRED_SUPPORT_FILES:
        path = BASE_DIR / rel_path
        if path.exists():
            _ok(f"support file present: {rel_path}")
        else:
            _fail(errors, f"Missing support file: {rel_path}")
    sample_input = BASE_DIR / "sample_inputs" / "full_transaction_input.json"
    if sample_input.exists():
        json.loads(sample_input.read_text(encoding="utf-8"))
        _ok(f"sample input JSON parses: {sample_input}")
    else:
        _warn(f"sample input not found: {sample_input}")


def _check_field_boxes(errors: list[str]) -> None:
    if not FIELD_BOXES_PATH.exists():
        return
    data = json.loads(FIELD_BOXES_PATH.read_text(encoding="utf-8"))
    missing_docs = REQUIRED_FIELD_DOCS - set(data)
    if missing_docs:
        _fail(errors, f"field_boxes.json missing document sections: {sorted(missing_docs)}")
        return
    for doc_key in sorted(REQUIRED_FIELD_DOCS):
        section = data[doc_key]
        template_name = section.get("template")
        fields = section.get("fields", [])
        if not template_name:
            _fail(errors, f"{doc_key} field map has no template")
        if not fields:
            _fail(errors, f"{doc_key} field map has no fields")
        for index, field in enumerate(fields):
            for key in ("key", "rect"):
                if key not in field:
                    _fail(errors, f"{doc_key} field #{index} missing '{key}'")
            rect = field.get("rect")
            if not isinstance(rect, list) or len(rect) != 4 or not all(isinstance(v, (int, float)) for v in rect):
                _fail(errors, f"{doc_key} field #{index} has invalid rect: {rect}")
    invoice_top = [f for f in data["invoice"]["fields"] if f.get("key") == "invoice_date"][0]
    coa_invoice = [f for f in data["coa"]["fields"] if f.get("key") == "invoice_date"][0]
    if "prefix" in invoice_top:
        _fail(errors, "Invoice top invoice_date field must not stamp an extra date: prefix")
    if invoice_top.get("origin", [0])[0] < 69:
        _fail(errors, "Invoice top invoice_date field starts too far left and may overlap the label")
    if "prefix" in coa_invoice:
        _fail(errors, "COA invoice_date field must not stamp an extra Date: prefix")
    if coa_invoice.get("origin", [0])[0] < 199:
        _fail(errors, "COA invoice_date field starts too far left and may overlap the label")
    _ok("field box JSON structure and invoice-date overlap guards passed")


def _check_templates(errors: list[str]) -> None:
    if importlib.util.find_spec("fitz") is None:
        _fail(errors, "Cannot open PDF templates because PyMuPDF/fitz is not installed")
        return
    import fitz

    for name in REQUIRED_TEMPLATES:
        path = TEMPLATE_DIR / name
        if not path.exists():
            _fail(errors, f"Missing template: {path}")
            continue
        doc = fitz.open(path)
        try:
            if doc.page_count < 1:
                _fail(errors, f"Template has no pages: {path}")
            else:
                _ok(f"template {name} page_count={doc.page_count} page_size={doc[0].rect}")
        finally:
            doc.close()


def _check_database(errors: list[str]) -> None:
    init_db(seed=True)
    _ok(f"database initialized: {DB_PATH}")
    with connect() as conn:
        tables = {row["name"] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        missing_tables = REQUIRED_TABLES - tables
        if missing_tables:
            _fail(errors, f"database missing tables: {sorted(missing_tables)}")
        else:
            _ok("database required tables exist")
        transaction_columns = {row["name"] for row in conn.execute("PRAGMA table_info(transactions)")}
        missing_columns = REQUIRED_TRANSACTION_COLUMNS - transaction_columns
        if missing_columns:
            _fail(errors, f"transactions table missing columns: {sorted(missing_columns)}")
        else:
            _ok("transactions table required columns exist")


def _check_public_url(public_url: str | None, errors: list[str], production: bool = False) -> None:
    if not public_url:
        message = "No public URL supplied. For production use: --public-url https://erp2.chemx.co.in"
        if production:
            _fail(errors, message)
        else:
            _warn(message)
        return
    parsed = urlparse(public_url if "://" in public_url else f"https://{public_url}")
    host = parsed.hostname or public_url
    _ok(f"configured public host: {host}")
    if host.lower() != "erp2.chemx.co.in":
        message = "Production host is expected to be erp2.chemx.co.in"
        if production:
            _fail(errors, message)
        else:
            _warn(message)
    if parsed.scheme != "https":
        message = "Production public URL should use HTTPS"
        if production:
            _fail(errors, message)
        else:
            _warn(message)
    try:
        socket.gethostbyname(host)
        _ok(f"DNS resolves for {host}")
    except OSError as exc:
        _warn(f"DNS did not resolve from this machine for {host}: {exc}")


def _check_windows_runtime_hints(production: bool) -> None:
    if platform.system() != "Windows":
        _warn("Not running on Windows here; Windows Scheduled Task/service checks must be run on Windows Server 2025.")
        return
    _ok("Running on Windows; use scripts/windows/register_startup_task.ps1 for 24x7 startup")
    if production:
        _ok("Production mode enabled; verify IIS/ARR or reverse proxy forwards HTTPS/WebSockets to 127.0.0.1:8501")


def main() -> None:
    parser = argparse.ArgumentParser(description="Precheck ChemX document automation before running on Linux or Windows Server.")
    parser.add_argument("--public-url", default=os.getenv("DOC_APP_PUBLIC_URL", ""), help="Expected public URL, e.g. https://erp2.chemx.co.in")
    parser.add_argument("--production", action="store_true", help="Require production-safe public URL settings.")
    args = parser.parse_args()

    setup_logging()
    errors: list[str] = []
    _check_python(errors)
    _check_packages(errors)
    _check_files_and_folders(errors)
    _check_field_boxes(errors)
    _check_templates(errors)
    _check_database(errors)
    _check_public_url(args.public_url, errors, production=args.production)
    _check_windows_runtime_hints(args.production)

    if errors:
        print("\nPreflight failed:")
        for error in errors:
            print(f"- {error}")
        raise SystemExit(1)
    print("\nPreflight passed.")


if __name__ == "__main__":
    main()
