"""Rebuild blank master templates from filled reference PDFs.

Critical rules:
- Remove ONLY old sample text values in approved dynamic fields.
- Preserve table lines, borders, logos, signatures, background colors and images.
- Do NOT paint white/color boxes. Final generated data is stamped transparently.
"""
from pathlib import Path
import json
import fitz

ROOT = Path(__file__).resolve().parents[1]
FIELD_BOXES_PATH = ROOT / "config" / "field_boxes.json"
SOURCE_DIR = ROOT / "source_filled_templates"
OUT_DIR = ROOT / "templates_pdf"

SOURCE_MAP = {
    "wt": "WT_FILLED_REFERENCE.pdf",
    "dc": "DC_FILLED_REFERENCE.pdf",
    "invoice": "INVOICE_FILLED_REFERENCE.pdf",
    "coa": "COA_FILLED_REFERENCE.pdf",
}
OUT_MAP = {
    "wt": "WT_TEMPLATE.pdf",
    "dc": "DC_TEMPLATE.pdf",
    "invoice": "INVOICE_TEMPLATE.pdf",
    "coa": "COA_TEMPLATE.pdf",
}

OLD_VALUES = {
    "wt": {
        "rst_no": "36796",
        "vehicle_no": "GJ-12-BZ-6369",
        "supplier": "CHMX",
        "material": "CHEMICAL",
        "party_short_name": "GIL",
        "source": "BROMINE",
        "gross_weight_kg": "35690",
        "gross_dt_line": "DATE: 12/01/2026 TIME: 11:26",
        "tare_weight_kg": "17590",
        "tare_dt_line": "DATE: 12/01/2026 TIME: 17:31*",
        "net_weight_kg": "18100",
        "net_words": "ONE EIGHT ONE ZERO ZERO Kg",
        "charges_rs": "0",
    },
    "dc": {
        "party_line": "GUJARAT INSECTICIDES LIMITED",
        "shipping_line": "GUJARAT INSECTICIDES LIMITED",
        "addr1_bill": "PLOT NO 805/806,GIDC ESTATE,",
        "addr2_bill": "ANKLESHWAR DIST BHARUCH-393002",
        "addr1_ship": "PLOT NO 805/806,GIDC ESTATE,",
        "addr2_ship": "ANKLESHWAR DIST BHARUCH-393002",
        "party_gstin": "24AAACG8436D1ZW",
        "ship_gstin": "24AAACG8436D1ZW",
        "challan_no": "251030",
        "delivery_time": "17:30",
        "invoice_date": "12/01/2026",
        "item_name_dc": "Liquid Bromine (ISO)",
        "hsn_code": "28013020",
        "quantity_kg": "18100",
        "unit": "Kg",
        "total_qty": "18100",
        "against_invoice_no": "GN001030",
    },
    "invoice": {
        "invoice_no": "GN001030",
        "transport_mode": "DOOR DILVERY",
        "transporter": "SHREE KARNI",
        "invoice_date": "12/01/2026",
        "vehicle_no_invoice": "GJ12BZ6369",
        "place": "ANKLESHWAR",
        "party_state_inline": "State:GUJARAT",
        "party_state_code": "24",
        "customer_po_number": "1400008683 / AKZ",
        "po_date": "06/01/2026",
        "billed_name_line": "GUJARAT INSECTICIDES LIMITED",
        "shipped_name_line": "GUJARAT INSECTICIDES LIMITED",
        "address_invoice": "PLOT NO 805/806,GIDCESTATE,ANKLESHWARE DIST BHARUCH-393002",
        "party_gstin": "24AAACG8436D1ZW",
        "party_state": "GUJARAT",
        "item_name_invoice": "Liquid Bromine",
        "hsn_code": "28013020",
        "unit": "Kg",
        "quantity_kg": "18100",
        "rate_per_kg": "305",
        "taxable_indian": ["55,20,500.00", "₹"],
        "taxable_plain": "5520500.00",
        "cgst_rate": "9",
        "cgst_amount": "496845.00",
        "sgst_rate": "9",
        "sgst_amount": "496845.00",
        "igst_rate": "0",
        "igst_amount_plain": "0.00",
        "total_qty": "18100",
        "grand_total_indian": ["65,14,190.00", "₹"],
        "amount_words": "Sixty Five Lakhs Fourteen Thousand One Hundread Ninty Only",
        "igst_amount_indian": ["₹ 0.00", "₹"],
        "tax_total_indian": ["₹ 9,93,690.00", "₹"],
        "round_off_indian": ["₹ 0.00", "₹"],
        "payment_received": "0.00",
        "balance_payment": "20227634.00",
    },
    "coa": {
        "coa_date_day": "12",
        "coa_date_suffix": "th",
        "coa_date_month_year": "January,2026",
        "mfg_date": "11/01/2026",
        "batch_no": "2026/01/11",
        "party_name": "GUJARAT INSECTICIDES LIMITED",
        "invoice_date": "12/01/2026",
        "invoice_no": "GN001030",
        "relative_density_result": "3.125",
        "relative_density_spec": "3.125",
        "bromine_result": "99.98%",
        "bromine_spec": ">99.90%",
        "chlorine_result": "46 PPM",
        "chlorine_spec": "<60 PPM",
        "iodine_result": "<0.01%",
        "iodine_spec": "<0.01%",
        "nvm_result": "52 PPM",
        "nvm_spec": "<150 PPM",
        "sulphate_result": "<0.01%",
        "sulphate_spec": "<0.01%",
        "moisture_result": "21 PPM",
        "moisture_spec": "<30 PPM",
        "iron_result": "4 PPM",
        "iron_spec": "<10 PPM",
    },
}

SEARCH_EXTRA = {
    # PyMuPDF sometimes separates these into multiple rectangles.
    "wt": {
        "gross_dt_line": ["DATE: 12/01/2026", "TIME: 11:26"],
        "tare_dt_line": ["DATE: 12/01/2026", "TIME: 17:31*"],
    },
}

PAD = 0.7

def intersects_enough(a: fitz.Rect, b: fitz.Rect) -> bool:
    inter = a & b
    if inter.is_empty:
        return False
    return inter.get_area() > 0.5


def redact_text_value(page: fitz.Page, field_rect: fitz.Rect, text: str, doc_key: str, key: str) -> int:
    hits = []
    for r in page.search_for(text):
        if intersects_enough(r, field_rect):
            hits.append(r)
    for r in hits:
        rr = fitz.Rect(r.x0 - PAD, r.y0 - PAD, r.x1 + PAD, r.y1 + PAD)
        page.add_redact_annot(rr, fill=False)
    if not hits:
        print(f"WARN no text hit: {doc_key}.{key} text={text!r} field={tuple(round(x,2) for x in field_rect)}")
    return len(hits)


def rebuild_one(doc_key: str, boxes: dict):
    src = SOURCE_DIR / SOURCE_MAP[doc_key]
    out = OUT_DIR / OUT_MAP[doc_key]
    doc = fitz.open(src)
    page = doc[0]
    total_hits = 0
    for field in boxes[doc_key]["fields"]:
        key = field["key"]
        field_rect = fitz.Rect(field["rect"])
        # Enlarge only for matching/filtering; the actual redaction is drawn on the text hit rectangle.
        match_rect = fitz.Rect(field_rect.x0 - 2, field_rect.y0 - 2, field_rect.x1 + 2, field_rect.y1 + 2)
        texts = []
        val = OLD_VALUES.get(doc_key, {}).get(key)
        if val is not None:
            if isinstance(val, list):
                texts.extend(val)
            else:
                texts.append(val)
        texts.extend(SEARCH_EXTRA.get(doc_key, {}).get(key, []))
        for text in texts:
            total_hits += redact_text_value(page, match_rect, str(text), doc_key, key)
    page.apply_redactions(
        images=fitz.PDF_REDACT_IMAGE_NONE,
        graphics=fitz.PDF_REDACT_LINE_ART_NONE,
        text=fitz.PDF_REDACT_TEXT_REMOVE,
    )

    # Some Word/PDF outputs convert bold table values into tiny vector glyph remnants.
    # Remove only those tiny remnants inside data cells; do not touch table borders.
    if doc_key == "dc":
        cleanup_rects = [
            fitz.Rect(370.0, 323.0, 398.0, 325.2),  # old item-row quantity glyph remnant
            fitz.Rect(475.4, 323.0, 490.0, 325.2),  # old item-row unit glyph remnant
        ]
        for cr in cleanup_rects:
            page.add_redact_annot(cr, fill=False)
        page.apply_redactions(
            images=fitz.PDF_REDACT_IMAGE_NONE,
            graphics=fitz.PDF_REDACT_LINE_ART_REMOVE_IF_TOUCHED,
            text=fitz.PDF_REDACT_TEXT_NONE,
        )

    doc.save(out, garbage=4, deflate=True)
    doc.close()
    print(f"rebuilt {out} text_hits={total_hits}")


def main():
    boxes = json.loads(FIELD_BOXES_PATH.read_text(encoding="utf-8"))
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    for key in ["wt", "dc", "invoice", "coa"]:
        rebuild_one(key, boxes)

if __name__ == "__main__":
    main()
