"""Application service layer — V9.

One public entry point: :func:`generate_transaction`.  Orchestration:

1. **Validation** via pydantic (:class:`transaction_docs.validation.TransactionInput`)
   so every field has a typed, friendly-error-messaged shape.
2. **Hydration** of selected party/PO references from the DB.
3. **E-way bill containment** via realpath comparison (no symlink escapes).
4. **Logic** call to compute every value the PDF templates need.
5. **Atomic write** — stamp PDFs into a temp dir, then ``os.replace`` into
   ``output/`` only after the DB row commits.  Lost UNIQUE invoice races
   leave zero garbage.
"""

from __future__ import annotations

import os
import shutil
import sqlite3
import tempfile
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from . import database as db
from .config import OUTPUT_DIR, SCAN_EFFECT_DPI
from .logging_config import audit, get_logger
from .logic import build_transaction
from .pdf_generator import generate_all
from .utils import fmt_iso_date, parse_display_date
from .validation import TransactionInput

log = get_logger(__name__)


# ---------------------------------------------------------------------------
# Internal helpers.
# ---------------------------------------------------------------------------


def _apply_party_to_input(data: dict, party: dict) -> None:
    data["company_name"] = party["company_name"]
    data["party_short_name"] = (
        party.get("short_name") or data.get("party_short_name") or ""
    )
    data["company_address"] = party["address"]
    data["company_gstin"] = party["gstin"]
    data["company_place"] = party["place"]
    data["company_state"] = party["state"]
    data["company_state_code"] = party["state_code"]


def _iso_po_date_to_display(iso_date: str) -> str:
    """Convert an ISO ``YYYY-MM-DD`` PO date back to display form."""
    if not iso_date:
        return ""
    try:
        return datetime.strptime(iso_date, "%Y-%m-%d").strftime("%d/%m/%Y")
    except ValueError:
        return iso_date


def hydrate_input_from_database(input_data: dict) -> dict:
    """Resolve selected party / PO references into a fully-populated input dict.

    Rules:
      1. ``selected_po_id`` → PO determines party AND PO date.
      2. ``selected_party_id`` (no PO) → party fields from DB.
      3. Typed PO that resolves uniquely → party + PO date derived.
      4. Typed PO that resolves to multiple parties → raise.
    """
    data = dict(input_data)
    selected_po_id = str(data.get("selected_po_id") or "").strip()
    selected_party_id = str(data.get("selected_party_id") or "").strip()

    if selected_po_id:
        po = db.get_po_with_party_by_id(int(selected_po_id))
        if not po:
            raise ValueError(
                f"Selected PO ID not found in database: {selected_po_id}"
            )
        _apply_party_to_input(data, po)
        data["customer_po_number"] = po["po_number"]
        data["customer_po_date"] = _iso_po_date_to_display(po["po_date"])
        data["selected_party_id"] = str(po["party_id"])
        log.info(
            "hydrated from selected_po_id=%s party_id=%s po=%s date=%s",
            selected_po_id, po["party_id"], po["po_number"], po["po_date"],
        )
        return data

    if selected_party_id:
        party = db.get_party_by_id(int(selected_party_id))
        if not party:
            raise ValueError(
                f"Selected party ID not found in database: {selected_party_id}"
            )
        _apply_party_to_input(data, party)
        log.info(
            "hydrated from selected_party_id=%s company=%s",
            selected_party_id, party["company_name"],
        )

    po_number = (data.get("customer_po_number") or "").strip().upper()
    if po_number:
        matches = db.find_pos_by_number(po_number)
        if matches:
            if selected_party_id:
                exact = [
                    m for m in matches
                    if int(m["party_id"]) == int(selected_party_id)
                ]
                if exact:
                    data["customer_po_date"] = _iso_po_date_to_display(
                        exact[0]["po_date"]
                    )
                    log.info(
                        "manual PO matched selected party; using stored po_date=%s",
                        exact[0]["po_date"],
                    )
                else:
                    raise ValueError(
                        f"PO number {po_number} exists, but not for the selected "
                        "party. Select the exact saved PO or enter a new PO number."
                    )
            elif len(matches) == 1:
                po = matches[0]
                _apply_party_to_input(data, po)
                data["customer_po_number"] = po["po_number"]
                data["customer_po_date"] = _iso_po_date_to_display(po["po_date"])
                data["selected_party_id"] = str(po["party_id"])
                log.info(
                    "derived party from unique PO number=%s party_id=%s",
                    po_number, po["party_id"],
                )
            else:
                party_names = ", ".join(sorted({m["company_name"] for m in matches}))
                raise ValueError(
                    f"PO number {po_number} exists for multiple parties: "
                    f"{party_names}. Select the exact PO from dropdown."
                )

    return data


def _selected_eway_bill_file(input_data: dict) -> str:
    """Validate the optional e-way bill path; reject anything outside root."""
    raw_path = str(input_data.get("eway_bill_file") or "").strip()
    if not raw_path:
        return ""

    path = Path(raw_path).expanduser()
    if not path.is_file():
        raise ValueError(f"Selected e-way bill file was not found: {raw_path}")

    from .database import get_eway_folder
    eway_root = get_eway_folder()
    real_path = os.path.realpath(path)
    real_root = os.path.realpath(Path(eway_root).expanduser())
    try:
        Path(real_path).resolve().relative_to(Path(real_root).resolve())
    except ValueError as exc:
        raise ValueError(
            f"E-way bill file must be inside {eway_root}: {raw_path}"
        ) from exc

    # PyMuPDF's insert_pdf() only accepts PDF sources.  Reject non-PDFs
    # early with a useful error message instead of silently dropping the
    # file from the dispatch packet (which is what V9.1 did before this fix).
    if Path(real_path).suffix.lower() != ".pdf":
        raise ValueError(
            f"E-way bill must be a PDF (got {Path(real_path).suffix}).  "
            f"If you have an HTML or XML e-way bill from the MIR portal, "
            f"open it in your browser and Print → Save as PDF, then re-select."
        )
    return real_path


# ---------------------------------------------------------------------------
# Main entry point.
# ---------------------------------------------------------------------------


def generate_transaction(input_data: dict, *, actor: str = "") -> dict:
    """Build, stamp, and persist a transaction in one all-or-nothing step.

    Args:
        input_data: Dict from the Streamlit form (or CLI JSON).  Pydantic
            validation is applied AFTER hydration so DB-derived values can
            satisfy required fields like GSTIN.
        actor: Username of the operator, for the audit trail.

    Returns:
        ``{"transaction_id": int, "values": dict, "outputs": dict[str, str]}``
    """
    db.init_db()

    # First hydrate (so the validator sees a complete dict), then validate.
    hydrated = hydrate_input_from_database(input_data)
    try:
        validated = TransactionInput.model_validate(hydrated)
    except ValidationError as exc:
        # Surface the first issue with a clean field-name + message.
        err = exc.errors()[0]
        loc = ".".join(str(p) for p in err["loc"])
        raise ValueError(f"{loc}: {err['msg']}") from exc

    eway_bill_file = _selected_eway_bill_file(hydrated)
    values = build_transaction(validated.to_legacy_dict())

    log.info(
        "transaction values built: invoice=%s challan=%s rst=%s net=%s",
        values["invoice_no"], values["challan_no"],
        values["rst_no"], values["net_weight_kg"],
    )

    if db.invoice_exists(values["invoice_no"]):
        raise ValueError(
            f"Invoice already exists in database: {values['invoice_no']}. "
            "Use a new invoice number."
        )

    output_dir = Path(OUTPUT_DIR)
    output_dir.mkdir(parents=True, exist_ok=True)
    tmpdir = Path(tempfile.mkdtemp(prefix="chemx-pdf-", dir=str(output_dir)))
    try:
        scan_packet = bool(input_data.get("scan_packet"))
        scan_dpi    = int(input_data.get("scan_dpi") or SCAN_EFFECT_DPI)
        outputs_tmp = generate_all(
            values,
            eway_bill_file=eway_bill_file,
            output_dir=tmpdir,
            scan_packet=scan_packet,
            scan_dpi=scan_dpi,
        )

        # Move temp PDFs to final names atomically.
        final_outputs: dict[str, Any] = {}
        for key, src_path in outputs_tmp.items():
            if not src_path:
                continue
            src = Path(src_path)
            if src.parent == tmpdir:
                dst = output_dir / src.name
                os.replace(src, dst)
                final_outputs[key] = dst
            else:
                # Static template (msds) or external file.
                final_outputs[key] = src

        if eway_bill_file:
            final_outputs["eway_bill"] = Path(eway_bill_file)

        party_id = db.upsert_party(values["company"])
        vehicle_id = db.upsert_vehicle(values["vehicle_no"])
        transporter_id = db.upsert_transporter(values["transporter"])

        po_id = None
        if values.get("customer_po_number"):
            existing_iso_date = db.get_po_date(
                party_id, values["customer_po_number"]
            )
            if existing_iso_date:
                values["po_date_iso"] = existing_iso_date
                values["po_date"] = _iso_po_date_to_display(existing_iso_date)
                log.info(
                    "PO %s exists for party_id=%s; using stored ISO date %s",
                    values["customer_po_number"], party_id, existing_iso_date,
                )
            else:
                if not values.get("po_date_iso"):
                    if values.get("po_date"):
                        values["po_date_iso"] = fmt_iso_date(
                            parse_display_date(values["po_date"])
                        )
                    else:
                        raise ValueError(
                            "New Customer PO selected/entered. PO Date is required."
                        )
            po_id = db.upsert_po(
                party_id,
                values["customer_po_number"],
                values["po_date_iso"],
            )

        transaction_row = {
            "invoice_no": values["invoice_no"],
            "invoice_date": values["invoice_date_iso"],
            "challan_no": values["challan_no"],
            "rst_no": values["rst_no"],
            "party_id": party_id,
            "vehicle_id": vehicle_id,
            "transporter_id": transporter_id,
            "po_id": po_id,
            "gross_weight_kg": values["gross_weight_kg"],
            "tare_weight_kg": values["tare_weight_kg"],
            "net_weight_kg": values["net_weight_kg"],
            "gross_datetime": values["gross_datetime_iso"],
            "tare_datetime": values["tare_datetime_iso"],
            "dc_date": values["dc_date_iso"],
            "dc_time": values["delivery_time"],
            "rate_per_kg": values["rate_per_kg"],
            "gst_percent": values["gst_percent"],
            "taxable_value": str(values["taxable"]),
            "cgst_amount": str(values["cgst"]),
            "sgst_amount": str(values["sgst"]),
            "igst_amount": str(values["igst"]),
            "grand_total": str(values["grand_total"]),
            "output_checklist_pdf": str(final_outputs.get("checklist", "")),
            "output_wt_pdf": str(final_outputs.get("wt", "")),
            "output_dc_pdf": str(final_outputs.get("dc", "")),
            "output_invoice_pdf": str(final_outputs.get("invoice", "")),
            "output_coa_pdf": str(final_outputs.get("coa", "")),
            "output_packet_pdf": str(final_outputs.get("package", "")),
            "output_eway_bill_file": eway_bill_file,
            "coa_mfg_date": values["mfg_date_iso"],
            "coa_batch_no": values["batch_no"],
            "coa_chlorine_result": values["chlorine_result"],
            "coa_nvm_result": values["nvm_result"],
            "coa_moisture_result": values["moisture_result"],
            "coa_iron_result": values["iron_result"],
            "created_by": (actor or "")[:64],
        }
        try:
            tx_id = db.insert_transaction(transaction_row)
        except sqlite3.IntegrityError as exc:
            raise ValueError(
                f"Invoice {values['invoice_no']} was just used by another "
                "operator. Pick a fresh invoice number and try again."
            ) from exc

        # Audit to both JSON-Lines (for archive) and in-DB (for SQL queries).
        audit_payload = {
            "transaction_id": tx_id,
            "actor": actor,
            "invoice_no": values["invoice_no"],
            "rst_no": values["rst_no"],
            "challan_no": values["challan_no"],
            "net_weight_kg": values["net_weight_kg"],
            "outputs": {k: str(v) for k, v in final_outputs.items()},
        }
        audit("transaction_generated", audit_payload)
        db.write_audit_event("transaction_generated", actor or None, audit_payload)

        return {
            "transaction_id": tx_id,
            "values": values,
            "outputs": {k: str(v) for k, v in final_outputs.items()},
        }
    except Exception:
        log.exception("transaction generation failed; cleaning up temp pdfs")
        shutil.rmtree(tmpdir, ignore_errors=True)
        raise
    finally:
        if tmpdir.exists():
            try:
                tmpdir.rmdir()
            except OSError:
                shutil.rmtree(tmpdir, ignore_errors=True)


def new_error_reference() -> str:
    """Short opaque reference (8 hex chars) for the UI + errors.log pairing."""
    return uuid.uuid4().hex[:8]
