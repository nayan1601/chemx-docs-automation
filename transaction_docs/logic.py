"""Business logic — V9.

Transforms validated form input (or the pydantic
:class:`transaction_docs.validation.TransactionInput`) into the dict of
values that the PDF stamping layer consumes and the database persists.

Two responsibilities live here:

1. Derivation of fields the operator does not enter directly — RST sequence,
   COA test results, COA MFG datetime, gross datetime (3–4 h before tare),
   challan number, GST split, etc.
2. Validation of fields the operator DOES enter, so corrupt data never lands
   on a stamped PDF.

V9 stores datetimes natively as ISO strings in the database; display strings
are produced here for the PDF stamper, which keeps the printed format
unchanged.
"""

from __future__ import annotations

import logging
import random  # noqa: S311 — used only for business jitter, not for security
from datetime import datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from . import database as db
from .config import (
    COA_BROMINE_RESULT, COA_BROMINE_SPEC,
    COA_CHLORINE_MAX_PPM, COA_CHLORINE_MIN_PPM, COA_CHLORINE_SPEC,
    COA_IODINE_RESULT, COA_IODINE_SPEC,
    COA_IRON_MAX_PPM, COA_IRON_MIN_PPM, COA_IRON_SPEC,
    COA_MFG_MAX_HOURS_BEFORE_DISPATCH, COA_MFG_MIN_HOURS_BEFORE_DISPATCH,
    COA_MOISTURE_MAX_PPM, COA_MOISTURE_MIN_PPM, COA_MOISTURE_SPEC,
    COA_NVM_MAX_PPM, COA_NVM_MIN_PPM, COA_NVM_SPEC,
    COA_RELATIVE_DENSITY_RESULT, COA_RELATIVE_DENSITY_SPEC,
    COA_SULPHATE_RESULT, COA_SULPHATE_SPEC,
    DEFAULT_GST_PERCENT, DEFAULT_HSN, DEFAULT_ITEM_DC, DEFAULT_ITEM_INVOICE,
    DEFAULT_MATERIAL, DEFAULT_PAYMENT_RECEIVED, DEFAULT_SOURCE,
    DEFAULT_SUPPLIER, DEFAULT_TRANSPORT_MODE, DEFAULT_UNIT,
    GROSS_MAX_MINUTES_BEFORE_TARE, GROSS_MIN_MINUTES_BEFORE_TARE,
    RST_DAILY_INCREMENT, RST_JITTER_MAX, RST_JITTER_MIN,
    RST_RANDOM_START_MAX, RST_RANDOM_START_MIN,
    RST_SAME_DAY_MAX_INCREMENT, RST_SAME_DAY_MIN_INCREMENT,
    SELLER_STATE_CODE,
)
from .utils import (
    amount_to_indian_words, challan_no_from_invoice, coa_date_parts,
    extract_invoice_serial, fmt_display_date, fmt_display_datetime,
    fmt_display_time, fmt_iso_date, fmt_iso_datetime,
    indian_number_format, money2,
    normalize_vehicle_for_weight,
    parse_display_date, parse_display_datetime, parse_iso_datetime,
    rupee_indian, split_address, vehicle_for_invoice,
    weight_digits_to_words_kg,
)

log = logging.getLogger(__name__)

_KNOWN_GST_PERCENTS = {
    Decimal("0"), Decimal("0.1"), Decimal("0.25"), Decimal("3"),
    Decimal("5"), Decimal("12"), Decimal("18"), Decimal("28"),
}


# ---------------------------------------------------------------------------
# RST sequencing.
# ---------------------------------------------------------------------------


def generate_or_validate_rst(tare_dt: datetime, provided_rst: Any | None = None) -> int:
    """Choose an RST number for this transaction.

    See README "Weight Slip" for the locked rule.  Behaviour:
      * Manual RST → used as-is (after sanity check).
      * No prior transaction → random anchor in [RST_RANDOM_START_MIN, MAX].
      * Same-day prior → small increment.
      * Different-day prior → ``day_delta × RST_DAILY_INCREMENT + jitter``.
    """
    if provided_rst not in (None, ""):
        rst = int(provided_rst)
        if rst <= 0:
            raise ValueError("RST No must be positive")
        log.info("using manually provided RST No %s", rst)
        return rst

    last = db.last_transaction_before_or_on(fmt_iso_date(tare_dt))
    if not last:
        rst = random.randint(RST_RANDOM_START_MIN, RST_RANDOM_START_MAX)  # noqa: S311
        log.info("no prior RST found; generated first random RST %s", rst)
        return rst

    last_rst = int(last["rst_no"])
    last_tare = parse_iso_datetime(last["tare_datetime"])
    day_delta = (tare_dt.date() - last_tare.date()).days
    if day_delta < 0:
        raise ValueError(
            "Cannot auto-generate RST for date earlier than last stored transaction"
        )
    if day_delta == 0:
        inc = random.randint(  # noqa: S311
            RST_SAME_DAY_MIN_INCREMENT, RST_SAME_DAY_MAX_INCREMENT
        )
    else:
        inc = (
            day_delta * RST_DAILY_INCREMENT
            + random.randint(RST_JITTER_MIN, RST_JITTER_MAX)  # noqa: S311
        )
        if inc <= 0:
            inc = 1
    rst = last_rst + inc
    log.info(
        "generated RST from last_rst=%s last_tare=%s day_delta=%s inc=%s rst=%s",
        last_rst, last_tare, day_delta, inc, rst,
    )
    return rst


# ---------------------------------------------------------------------------
# Datetime derivations.
# ---------------------------------------------------------------------------


def derive_gross_datetime(
    tare_dt: datetime, gross_datetime: str | None = None
) -> datetime:
    """Return the weight-slip 'first/gross' timestamp."""
    if gross_datetime:
        gdt = parse_display_datetime(gross_datetime)
        delta_min = int((tare_dt - gdt).total_seconds() // 60)
        if delta_min < GROSS_MIN_MINUTES_BEFORE_TARE:
            raise ValueError(
                "Gross/first time must be at least 3 hours before tare/second time"
            )
        return gdt
    minutes = random.randint(  # noqa: S311
        GROSS_MIN_MINUTES_BEFORE_TARE, GROSS_MAX_MINUTES_BEFORE_TARE
    )
    gdt = tare_dt - timedelta(minutes=minutes)
    log.info(
        "generated gross datetime %s by subtracting %s minutes from tare %s",
        gdt, minutes, tare_dt,
    )
    return gdt


# ---------------------------------------------------------------------------
# Party helpers.
# ---------------------------------------------------------------------------


def derive_party_short_name(company_name: str, provided: str | None = None) -> str:
    if provided:
        return provided.strip().upper()
    words = [w for w in (company_name or "").replace("&", " ").split() if w]
    if len(words) >= 2:
        return "".join(w[0] for w in words[:4]).upper()
    return (company_name or "")[:6].upper()


# ---------------------------------------------------------------------------
# Money / GST.
# ---------------------------------------------------------------------------


def _safe_decimal(value: str, field_name: str) -> Decimal:
    try:
        return Decimal(str(value).strip() or "0")
    except Exception as exc:
        raise ValueError(
            f"Invalid numeric value for {field_name}: {value!r}"
        ) from exc


def _validate_gst(gst: Decimal) -> None:
    if gst < 0:
        raise ValueError("GST % cannot be negative")
    if gst > Decimal("50"):
        raise ValueError("GST % cannot exceed 50; check your entry")
    if gst not in _KNOWN_GST_PERCENTS:
        log.warning(
            "GST %% %s is not a standard Indian rate; allowed but please verify",
            gst,
        )


def compute_invoice_amounts(
    quantity_kg: int,
    rate_per_kg: str,
    gst_percent: str,
    party_state_code: str,
) -> dict:
    """Compute taxable / CGST / SGST / IGST / grand_total / round_off."""
    qty = Decimal(int(quantity_kg))
    rate = _safe_decimal(rate_per_kg, "Rate / Kg")
    gst = _safe_decimal(gst_percent, "GST %")
    _validate_gst(gst)
    if rate < 0:
        raise ValueError("Rate / Kg cannot be negative")

    taxable = money2(qty * rate)
    if party_state_code == SELLER_STATE_CODE:
        cgst = money2(taxable * (gst / Decimal("2")) / Decimal("100"))
        sgst = money2(taxable * (gst / Decimal("2")) / Decimal("100"))
        igst = money2(0)
    else:
        cgst = money2(0)
        sgst = money2(0)
        igst = money2(taxable * gst / Decimal("100"))
    total = money2(taxable + cgst + sgst + igst)
    rounded_total = total.quantize(Decimal("1"), rounding=ROUND_HALF_UP)
    round_off = money2(rounded_total - total)
    half_rate = (gst / Decimal("2")).quantize(Decimal("1"))
    return {
        "taxable": taxable,
        "cgst": cgst,
        "sgst": sgst,
        "igst": igst,
        "grand_total": money2(rounded_total),
        "round_off": round_off,
        "cgst_rate": (
            str(half_rate) if party_state_code == SELLER_STATE_CODE else "0"
        ),
        "sgst_rate": (
            str(half_rate) if party_state_code == SELLER_STATE_CODE else "0"
        ),
        "igst_rate": (
            str(gst.quantize(Decimal("1")))
            if party_state_code != SELLER_STATE_CODE
            else "0"
        ),
    }


# ---------------------------------------------------------------------------
# COA.
# ---------------------------------------------------------------------------


def derive_coa_mfg_datetime(tare_dt: datetime) -> datetime:
    """ALWAYS random 12-15 hours before tare (locked rule)."""
    minutes = random.randint(  # noqa: S311
        COA_MFG_MIN_HOURS_BEFORE_DISPATCH * 60,
        COA_MFG_MAX_HOURS_BEFORE_DISPATCH * 60,
    )
    mdt = tare_dt - timedelta(minutes=minutes)
    log.info(
        "generated COA MFG datetime=%s by subtracting %s minutes from tare=%s",
        mdt, minutes, tare_dt,
    )
    return mdt


def batch_no_from_mfg_date(mfg_dt: datetime) -> str:
    """Batch number = reverse of MFG date: DD/MM/YYYY -> YYYY/MM/DD."""
    return mfg_dt.strftime("%Y/%m/%d")


def random_ppm(min_value: int, max_value: int, label: str) -> str:
    value = random.randint(min_value, max_value)  # noqa: S311
    log.info(
        "generated COA %s=%s PPM within range %s-%s",
        label, value, min_value, max_value,
    )
    return f"{value} PPM"


def build_coa_values(values: dict, invoice_date_dt: datetime, tare_dt: datetime) -> dict:
    mfg_dt = derive_coa_mfg_datetime(tare_dt)
    coa = {
        **coa_date_parts(invoice_date_dt),
        "mfg_date": fmt_display_date(mfg_dt),
        "mfg_datetime": fmt_display_datetime(mfg_dt),
        "mfg_date_iso": fmt_iso_date(mfg_dt),
        "batch_no": batch_no_from_mfg_date(mfg_dt),
        "relative_density_result": COA_RELATIVE_DENSITY_RESULT,
        "relative_density_spec": COA_RELATIVE_DENSITY_SPEC,
        "bromine_result": COA_BROMINE_RESULT,
        "bromine_spec": COA_BROMINE_SPEC,
        "iodine_result": COA_IODINE_RESULT,
        "iodine_spec": COA_IODINE_SPEC,
        "sulphate_result": COA_SULPHATE_RESULT,
        "sulphate_spec": COA_SULPHATE_SPEC,
        "chlorine_result": random_ppm(
            COA_CHLORINE_MIN_PPM, COA_CHLORINE_MAX_PPM, "chlorine"
        ),
        "chlorine_spec": COA_CHLORINE_SPEC,
        "nvm_result": random_ppm(
            COA_NVM_MIN_PPM, COA_NVM_MAX_PPM, "non_volatile_matter"
        ),
        "nvm_spec": COA_NVM_SPEC,
        "moisture_result": random_ppm(
            COA_MOISTURE_MIN_PPM, COA_MOISTURE_MAX_PPM, "moisture"
        ),
        "moisture_spec": COA_MOISTURE_SPEC,
        "iron_result": random_ppm(COA_IRON_MIN_PPM, COA_IRON_MAX_PPM, "iron"),
        "iron_spec": COA_IRON_SPEC,
    }
    log.info(
        "built COA values invoice=%s date=%s mfg_date=%s batch_no=%s",
        values.get("invoice_no"), values.get("invoice_date"),
        coa["mfg_date"], coa["batch_no"],
    )
    return coa


# ---------------------------------------------------------------------------
# Main transaction builder.
# ---------------------------------------------------------------------------


def build_transaction(input_data: dict) -> dict:
    """Convert validated form input into the full dict for PDF + DB.

    Returned dict has both display and ISO forms of every datetime so the
    DB writer and the PDF stamper each grab what they need.
    """
    log.info("building transaction for invoice_no=%s", input_data.get("invoice_no"))
    invoice_no = input_data["invoice_no"].strip().upper()
    extract_invoice_serial(invoice_no)

    tare_dt = parse_display_datetime(input_data["tare_datetime"])

    invoice_date_mode = input_data.get("invoice_date_mode", "manual")
    if invoice_date_mode == "weight_tare_date":
        invoice_date_dt = tare_dt.replace(hour=0, minute=0, second=0, microsecond=0)
    else:
        invoice_date_dt = parse_display_date(input_data["invoice_date"])

    dc_date_mode = input_data.get("dc_date_mode", "invoice_date")
    if dc_date_mode == "weight_tare_date":
        dc_date_dt = tare_dt.replace(hour=0, minute=0, second=0, microsecond=0)
    else:
        dc_date_dt = invoice_date_dt

    gross_dt = derive_gross_datetime(tare_dt, input_data.get("gross_datetime"))
    vehicle_no = normalize_vehicle_for_weight(input_data["vehicle_no"])
    gross = int(input_data["gross_weight_kg"])
    tare = int(input_data["tare_weight_kg"])
    if gross <= 0 or tare <= 0:
        raise ValueError("Gross and tare weights must be positive")
    if gross <= tare:
        raise ValueError("Gross weight must be greater than tare weight")
    net = gross - tare

    rst_no = generate_or_validate_rst(tare_dt, input_data.get("rst_no"))
    challan_no = input_data.get("challan_no") or challan_no_from_invoice(
        invoice_no, invoice_date_dt
    )

    company_name = input_data["company_name"].strip().upper()
    if not company_name:
        raise ValueError("Company / party name cannot be blank")
    short_name = derive_party_short_name(
        company_name, input_data.get("party_short_name")
    )
    party = {
        "company_name": company_name,
        "short_name": short_name,
        "address": input_data["company_address"].strip().upper(),
        "gstin": input_data["company_gstin"].strip().upper(),
        "place": input_data["company_place"].strip().upper(),
        "state": input_data["company_state"].strip().upper(),
        "state_code": str(input_data["company_state_code"]).strip(),
    }
    if not party["gstin"]:
        raise ValueError("Party GSTIN cannot be blank")

    rate = str(input_data["rate_per_kg"])
    gst_percent = str(input_data.get("gst_percent", DEFAULT_GST_PERCENT))
    amounts = compute_invoice_amounts(net, rate, gst_percent, party["state_code"])

    po_number = (input_data.get("customer_po_number") or "").strip()
    po_date_display = (input_data.get("customer_po_date") or "").strip()
    po_date_iso = ""
    if po_date_display:
        po_date_iso = fmt_iso_date(parse_display_date(po_date_display))

    transporter = (
        (input_data.get("transporter") or "").strip().upper() or "SHREE KARNI"
    )

    values: dict[str, Any] = {
        "invoice_no": invoice_no,
        "invoice_date_dt": invoice_date_dt,
        "invoice_date": fmt_display_date(invoice_date_dt),
        "invoice_date_iso": fmt_iso_date(invoice_date_dt),
        "challan_no": str(challan_no),
        "rst_no": int(rst_no),
        "vehicle_no": vehicle_no,
        "vehicle_no_invoice": vehicle_for_invoice(vehicle_no),
        "gross_weight_kg": gross,
        "tare_weight_kg": tare,
        "net_weight_kg": net,
        "gross_datetime_dt": gross_dt,
        "tare_datetime_dt": tare_dt,
        "gross_datetime": fmt_display_datetime(gross_dt),
        "tare_datetime": fmt_display_datetime(tare_dt),
        "gross_datetime_iso": fmt_iso_datetime(gross_dt),
        "tare_datetime_iso": fmt_iso_datetime(tare_dt),
        "gross_dt_line": (
            f"DATE: {fmt_display_date(gross_dt)} "
            f"TIME: {fmt_display_time(gross_dt)}"
        ),
        "tare_dt_line": (
            f"DATE: {fmt_display_date(tare_dt)} "
            f"TIME: {fmt_display_time(tare_dt)}*"
        ),
        "delivery_time": fmt_display_time(tare_dt),
        "dc_date": fmt_display_date(dc_date_dt),
        "dc_date_iso": fmt_iso_date(dc_date_dt),
        "supplier": DEFAULT_SUPPLIER,
        "material": DEFAULT_MATERIAL,
        "source": DEFAULT_SOURCE,
        "party_short_name": short_name,
        "party_name": company_name,
        "company": party,
        "party_line": company_name,
        "shipping_line": company_name,
        "party_gstin": party["gstin"],
        "ship_gstin": party["gstin"],
        "party_state": party["state"],
        "party_state_inline": f"State:{party['state']}",
        "party_state_code": party["state_code"],
        "place": party["place"],
        "item_name_dc": input_data.get("item_name_dc", DEFAULT_ITEM_DC),
        "item_name_invoice": input_data.get("item_name_invoice", DEFAULT_ITEM_INVOICE),
        "hsn_code": input_data.get("hsn_code", DEFAULT_HSN),
        "quantity_kg": net,
        "total_qty": net,
        "unit": DEFAULT_UNIT,
        "against_invoice_no": invoice_no,
        "rate_per_kg": str(rate),
        "gst_percent": gst_percent,
        "transport_mode": input_data.get("transport_mode", DEFAULT_TRANSPORT_MODE),
        "transporter": transporter,
        "customer_po_number": po_number,
        "po_date": po_date_display,
        "po_date_iso": po_date_iso,
        "charges_rs": int(input_data.get("charges_rs", 0)),
        "net_words": weight_digits_to_words_kg(net),
        "payment_received": DEFAULT_PAYMENT_RECEIVED,
        "balance_payment": indian_number_format(amounts["grand_total"]),
        "amount_words": amount_to_indian_words(amounts["grand_total"]),
        "taxable": amounts["taxable"],
        "cgst": amounts["cgst"],
        "sgst": amounts["sgst"],
        "igst": amounts["igst"],
        "grand_total": amounts["grand_total"],
        "round_off": amounts["round_off"],
        "cgst_rate": amounts["cgst_rate"],
        "sgst_rate": amounts["sgst_rate"],
        "igst_rate": amounts["igst_rate"],
    }
    addr = split_address(party["address"], 2)
    values.update({
        "addr1_bill": addr[0], "addr2_bill": addr[1],
        "addr1_ship": addr[0], "addr2_ship": addr[1],
        "address_invoice": party["address"].replace("|", ","),
        "billed_name_line": company_name,
        "shipped_name_line": company_name,
    })
    values.update(format_amount_fields(values))
    values.update(build_coa_values(values, invoice_date_dt, tare_dt))
    return values


def format_amount_fields(values: dict) -> dict:
    taxable = values["taxable"]
    cgst = values["cgst"]
    sgst = values["sgst"]
    igst = values["igst"]
    grand = values["grand_total"]
    round_off = values["round_off"]
    return {
        "taxable_indian": indian_number_format(taxable),
        "taxable_plain": f"{taxable:.2f}",
        "cgst_amount": f"{cgst:.2f}",
        "sgst_amount": f"{sgst:.2f}",
        "igst_amount_plain": f"{igst:.2f}",
        "igst_amount_indian": rupee_indian(igst),
        "tax_total_indian": rupee_indian(cgst + sgst + igst),
        "grand_total_indian": rupee_indian(grand),
        "round_off_indian": rupee_indian(round_off),
    }
