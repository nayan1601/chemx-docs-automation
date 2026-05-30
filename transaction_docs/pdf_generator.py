"""PDF stamping engine.

This module is *deliberately conservative*.  The locked PDF templates in
``templates_pdf/`` and the coordinate / font / alignment map in
``config/field_boxes.json`` are the source of truth for visual layout — this
module does NOT second-guess them.  Its job is to:

1. Open a locked template PDF.
2. For each field in the field-box map, render the supplied text inside the
   stamping rectangle, with the right alignment, the right font, and a font
   size that auto-shrinks until the text fits.
3. Save the stamped PDF using PyMuPDF's ``garbage=4, deflate=True`` options so
   the output stays small.

The only V8.1 change in this file is the optional ``output_dir`` parameter on
:func:`generate_all` — the service layer passes a temp dir so PDF generation
can be atomic with the DB insert.  Every other line is preserved verbatim.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable
from pathlib import Path
from typing import Any

import fitz

from .config import FIELD_BOXES_PATH, OUTPUT_DIR, TEMPLATE_DIR
from .logging_config import get_logger
from .scan_effect import apply_scan_effect

log = get_logger(__name__)

RESOURCE_RE = re.compile(r"F\d+$")

CENTER_KEYS = {
    "quantity_kg", "total_qty", "unit", "hsn_code", "rate_per_kg",
    "cgst_rate", "sgst_rate", "igst_rate",
    "taxable_plain", "cgst_amount", "sgst_amount", "igst_amount_plain",
    "net_weight_kg", "gross_weight_kg", "tare_weight_kg",
    "charges_rs", "grand_total_indian", "taxable_indian",
    "round_off_indian", "party_state_code",
}
RIGHT_KEYS = {
    "grand_total_indian", "taxable_indian", "taxable_plain",
    "cgst_amount", "sgst_amount", "igst_amount_plain",
    "tax_total_indian", "round_off_indian",
    "balance_payment", "payment_received",
}
LINE_HEIGHT_FACTOR = 1.15
MIN_FONT_SIZE = 5.5

#: PyMuPDF needs a real Unicode font for the ₹ glyph.  We try a few well-known
#: locations on Linux first, then Windows — first hit wins.
UNICODE_FONT_CANDIDATES = [
    Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
    Path("/usr/share/fonts/truetype/dejavu/DejaVuSansCondensed.ttf"),
    Path("C:/Windows/Fonts/arial.ttf"),
    Path("C:/Windows/Fonts/seguisym.ttf"),
    Path("C:/Windows/Fonts/Nirmala.ttf"),
]


def _unicode_fontfile() -> str | None:
    """Return the first existing Unicode font path, or None if none found."""
    for path in UNICODE_FONT_CANDIDATES:
        if path.exists():
            return str(path)
    return None


def load_field_boxes() -> dict:
    """Load and return the entire field-box map as a Python dict."""
    with FIELD_BOXES_PATH.open("r", encoding="utf-8") as f:
        return json.load(f)


def _resource_font_name(field_font: str) -> str:
    """Heuristic to surface a PDF resource font name like ``F1``/``F3``."""
    if "+" in field_font:
        maybe = field_font.split("+")[-1]
        if RESOURCE_RE.match(maybe):
            return maybe
    if RESOURCE_RE.match(field_font):
        return field_font
    return "helv"


def _font_candidates(
    doc_key: str, field: dict, text: str = ""
) -> list[tuple[str, str | None]]:
    """Return an ordered list of ``(fontname, fontfile)`` to try.

    The first entry must render correctly for the supplied text, otherwise
    later entries are tried.  For text containing the rupee symbol we put a
    real Unicode font at the head of the list so PyMuPDF doesn't fall back to
    a missing-glyph marker.
    """
    candidates: list[tuple[str, str | None]] = []
    if "\u20b9" in text:
        unicode_font = _unicode_fontfile()
        if unicode_font:
            candidates.append(("UnicodeFallback", unicode_font))
    if doc_key in {"wt", "coa"}:
        candidates.extend([("cour", None), ("helv", None)])
    else:
        candidates.extend([("helv", None), ("cour", None)])
    deduped: list[tuple[str, str | None]] = []
    seen: set[str] = set()
    for item in candidates:
        if item[0] not in seen:
            deduped.append(item)
            seen.add(item[0])
    return deduped


def _prepare_text(value: Any) -> str:
    """Normalise a stamped value: convert ``|`` to newline."""
    text = str(value)
    return text.replace("|", "\n")


def _alignment_for_key(key: str) -> str:
    """Default text alignment for a field key (overridable in field_boxes)."""
    if key in CENTER_KEYS:
        return "center"
    if key in RIGHT_KEYS:
        return "right"
    return "left"


def _line_width(
    text: str, fontname: str, fontsize: float, fontfile: str | None = None
) -> float:
    """Measure rendered width of ``text`` at the given font/size."""
    if not text:
        return 0.0
    try:
        if fontfile:
            return fitz.Font(fontfile=fontfile).text_length(text, fontsize=fontsize)
        return fitz.get_text_length(text, fontname=fontname, fontsize=fontsize)
    except Exception:
        # Fallback approximation when fitz can't measure (e.g. missing glyphs).
        return len(text) * fontsize * 0.55


def _fit_font_size(
    text: str, rect: fitz.Rect, fontname: str,
    desired: float, fontfile: str | None = None,
) -> float:
    """Return the largest font size at which ``text`` still fits in ``rect``.

    Starts at ``desired`` and shrinks by 0.2 points at a time until the text
    fits both horizontally and vertically inside the rectangle, never going
    below :data:`MIN_FONT_SIZE`.
    """
    lines = text.splitlines() or [""]
    usable_w = max(1.0, rect.width - 2.0)
    usable_h = max(1.0, rect.height - 1.0)
    size = desired
    while size >= MIN_FONT_SIZE:
        max_w = max(_line_width(line, fontname, size, fontfile) for line in lines)
        total_h = len(lines) * size * LINE_HEIGHT_FACTOR
        if max_w <= usable_w and total_h <= usable_h:
            return size
        size -= 0.2
    return MIN_FONT_SIZE


def _draw_text_lines(
    page: fitz.Page, rect: fitz.Rect, text: str,
    fontname: str, fontsize: float, align: str,
    origin=None, fontfile: str | None = None,
) -> None:
    """Draw possibly-multi-line ``text`` inside ``rect`` with alignment."""
    lines = text.splitlines() or [""]
    line_step = fontsize * LINE_HEIGHT_FACTOR
    total_h = len(lines) * line_step
    if origin is not None:
        baseline_y = float(origin[1])
    else:
        top_padding = max(0.5, (rect.height - total_h) / 2)
        baseline_y = rect.y0 + top_padding + fontsize
    for idx, line in enumerate(lines):
        w = _line_width(line, fontname, fontsize, fontfile)
        if align == "center":
            x = rect.x0 + max(0.5, (rect.width - w) / 2)
        elif align == "right":
            x = rect.x1 - w - 0.8
        else:
            x = rect.x0 + 0.8
        y = baseline_y + idx * line_step
        page.insert_text(
            (x, y), line,
            fontname=fontname, fontfile=fontfile,
            fontsize=fontsize, color=(0, 0, 0), overlay=True,
        )


def _stamp_field(page: fitz.Page, doc_key: str, field: dict, value: Any) -> None:
    """Render a single field's value onto the page.

    The template is locked: old sample values were removed once in the blank
    masters, so we stamp on a *transparent* background — never draw a white
    rectangle to cover up existing text.
    """
    text = _prepare_text(value)
    if field.get("prefix"):
        text = f"{field['prefix']}{text}"
    rect = fitz.Rect(field["rect"])
    align = field.get("align") or _alignment_for_key(field["key"])
    desired_size = float(field.get("size", 9.5))
    candidates = _font_candidates(doc_key, field, text)

    last_exc: Exception | None = None
    for fontname, fontfile in candidates:
        try:
            fitted_size = _fit_font_size(text, rect, fontname, desired_size, fontfile)
            _draw_text_lines(
                page, rect, text, fontname, fitted_size,
                align, field.get("origin"), fontfile,
            )
            log.debug(
                "stamped doc=%s key=%s text=%r rect=%s font=%s "
                "desired_size=%s fitted_size=%s align=%s",
                doc_key, field["key"], text, tuple(rect),
                fontname, desired_size, fitted_size, align,
            )
            return
        except Exception as exc:
            last_exc = exc
            log.exception(
                "failed to stamp doc=%s key=%s with font=%s",
                doc_key, field["key"], fontname,
            )
    if last_exc:
        raise last_exc


def _template_path(template_name: str) -> Path:
    """Resolve template names while tolerating the historical TAMPLATE spelling."""
    path = TEMPLATE_DIR / template_name
    if path.exists():
        return path
    alternatives = []
    if "TEMPLATE" in template_name:
        alternatives.append(TEMPLATE_DIR / template_name.replace("TEMPLATE", "TAMPLATE"))
    if "TAMPLATE" in template_name:
        alternatives.append(TEMPLATE_DIR / template_name.replace("TAMPLATE", "TEMPLATE"))
    alternatives.extend([
        TEMPLATE_DIR / template_name.lower(),
        TEMPLATE_DIR / template_name.upper(),
    ])
    for candidate in alternatives:
        if candidate.exists():
            return candidate
    return path


def _ensure_checklist_template() -> Path:
    """Create a lightweight checklist template if none is present on disk."""
    template = _template_path("CHECKLIST_TEMPLATE.pdf")
    if template.exists():
        return template
    template.parent.mkdir(parents=True, exist_ok=True)
    doc = fitz.open()
    try:
        page = doc.new_page(width=612, height=792)
        black = (0, 0, 0)
        blue = (0.06, 0.20, 0.45)
        page.insert_text((36, 42), "CHEMX SPECIALITY CHEMICALS",
                         fontsize=14, fontname="helv", color=blue)
        page.insert_text((36, 64), "DISPATCH CHECKLIST",
                         fontsize=18, fontname="helv", color=black)
        page.draw_line((36, 76), (576, 76), color=black, width=0.8)
        labels = [
            ("Invoice No", 36, 112), ("Invoice Date", 330, 112),
            ("Delivery Challan No", 36, 148), ("DC Date", 330, 148),
            ("Customer / Party", 36, 184),
            ("GSTIN", 36, 222), ("Place", 330, 222),
            ("Vehicle No", 36, 258), ("Transporter", 330, 258),
            ("PO Number", 36, 294), ("PO Date", 330, 294),
            ("Material", 36, 330), ("HSN", 330, 330),
            ("Net Weight (Kg)", 36, 366),
        ]
        for label, x, y in labels:
            page.insert_text((x, y), f"{label}:", fontsize=9, fontname="helv", color=black)
            page.draw_line((x + 92, y + 2), (x + 240, y + 2),
                           color=(0.4, 0.4, 0.4), width=0.5)
        start_y = 420
        page.insert_text((36, start_y - 16), "Document dispatch order verification",
                         fontsize=11, fontname="helv", color=black)
        rows = [
            "Checklist prepared", "Delivery challan attached", "E-way bill attached",
            "Invoice attached", "COA attached", "Weight slip attached", "MSDS attached",
        ]
        for idx, row in enumerate(rows):
            y = start_y + idx * 34
            page.draw_rect(fitz.Rect(36, y - 16, 52, y), color=black, width=0.8)
            page.insert_text((62, y - 3), row, fontsize=10, fontname="helv", color=black)
        page.insert_text((36, 700), "Prepared By:", fontsize=9, fontname="helv")
        page.draw_line((105, 702), (260, 702), color=(0.4, 0.4, 0.4), width=0.5)
        page.insert_text((330, 700), "Checked By:", fontsize=9, fontname="helv")
        page.draw_line((395, 702), (550, 702), color=(0.4, 0.4, 0.4), width=0.5)
        doc.save(template, garbage=4, deflate=True)
    finally:
        doc.close()
    log.info("generated checklist template at %s", template)
    return template


def _static_pdf_path(*names: str) -> Path | None:
    """First existing file from a list of candidate template names."""
    for name in names:
        path = _template_path(name)
        if path.exists():
            return path
    return None


def merge_pdfs(output_path: Path, ordered_paths: Iterable[Path]) -> Path:
    """Concatenate the supplied PDFs into a single dispatch packet."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    merged = fitz.open()
    try:
        for path in ordered_paths:
            if not path or not Path(path).is_file():
                log.warning("dispatch packet skipping missing PDF: %s", path)
                continue
            source = fitz.open(path)
            try:
                merged.insert_pdf(source)
            finally:
                source.close()
        if merged.page_count == 0:
            raise ValueError("No PDF files were available to build the dispatch packet")
        merged.save(output_path, garbage=4, deflate=True)
    finally:
        merged.close()
    log.info("saved dispatch packet pdf %s", output_path)
    return output_path


def stamp_pdf(doc_key: str, values: dict[str, Any], output_path: Path) -> Path:
    """Stamp every field listed under ``doc_key`` in the field-box map."""
    boxes = load_field_boxes()[doc_key]
    template_path = _template_path(boxes["template"])
    output_path.parent.mkdir(parents=True, exist_ok=True)
    log.info("stamping %s template=%s output=%s",
             doc_key, template_path, output_path)
    doc = fitz.open(template_path)
    try:
        page = doc[0]
        for field in boxes["fields"]:
            key = field["key"]
            if key not in values:
                log.warning("field key missing in values: doc=%s key=%s",
                            doc_key, key)
                continue
            _stamp_field(page, doc_key, field, values[key])
        doc.save(output_path, garbage=4, deflate=True)
    finally:
        doc.close()
    log.info("saved stamped pdf %s", output_path)
    return output_path


def generate_all(
    values: dict,
    eway_bill_file: str = "",
    output_dir: Path | str | None = None,
    scan_packet: bool = False,
    scan_dpi: int = 200,
) -> dict:
    """Stamp the 5 generated PDFs (+ checklist + dispatch packet) and return paths.

    Args:
        values: The fully-built transaction dict from
            :func:`transaction_docs.logic.build_transaction`.
        eway_bill_file: Optional path to an e-way bill PDF to bundle into the
            dispatch packet.
        output_dir: Where to write all generated PDFs.  Defaults to
            :data:`transaction_docs.config.OUTPUT_DIR`.  The service layer
            passes a temp directory for atomic generation.
    """
    invoice_safe = values["invoice_no"].replace("/", "-")
    out_dir = Path(output_dir) if output_dir else OUTPUT_DIR
    out_dir.mkdir(parents=True, exist_ok=True)

    _ensure_checklist_template()
    paths: dict[str, Any] = {
        "checklist": out_dir / f"CHECKLIST_{invoice_safe}.pdf",
        "dc":        out_dir / f"DC_{values['challan_no']}_{invoice_safe}.pdf",
        "invoice":   out_dir / f"INV_{invoice_safe}.pdf",
        "coa":       out_dir / f"COA_{invoice_safe}.pdf",
        "wt":        out_dir / f"WT_{values['rst_no']}_{invoice_safe}.pdf",
        "package":   out_dir / f"DISPATCH_PACKET_{invoice_safe}.pdf",
    }
    stamp_pdf("checklist", values, paths["checklist"])
    stamp_pdf("dc",        values, paths["dc"])
    stamp_pdf("invoice",   values, paths["invoice"])
    stamp_pdf("coa",       values, paths["coa"])
    stamp_pdf("wt",        values, paths["wt"])

    if eway_bill_file:
        paths["eway_bill"] = Path(eway_bill_file)

    msds_path = _static_pdf_path("MSDS_TEMPLATE.pdf", "MSDS_TAMPLATE.pdf")
    if msds_path:
        paths["msds"] = msds_path
    else:
        log.warning(
            "MSDS template PDF not found; dispatch packet will omit MSDS until "
            "templates_pdf/MSDS_TEMPLATE.pdf or MSDS_TAMPLATE.pdf is added"
        )

    package_order = [
        paths["checklist"],
        paths["dc"],
        paths.get("eway_bill"),
        paths["invoice"],
        paths["coa"],
        paths["wt"],
        paths.get("msds"),
    ]
    merge_pdfs(paths["package"], [Path(path) for path in package_order if path])

    # Optional scanned-look version, alongside the vector original.
    if scan_packet:
        scanned_path = out_dir / f"DISPATCH_PACKET_{invoice_safe}_SCANNED.pdf"
        apply_scan_effect(paths["package"], scanned_path, dpi=scan_dpi)
        paths["package_scanned"] = scanned_path

    return paths
