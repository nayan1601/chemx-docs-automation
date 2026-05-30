"""Pure-Python helpers for date/time formatting, numeric formatting,
identifier validation, and Indian number-to-words conversion.

This module is intentionally side-effect-free and import-light so it can be
re-used by every layer (auth, database, logic, PDF, UI).

In V9 the database stores datetimes natively in ISO ``YYYY-MM-DD HH:MM:SS``
form — display formatting happens at the UI/PDF stamp layer via the
helpers exported here.
"""

from __future__ import annotations

import re
import textwrap
from datetime import datetime
from decimal import Decimal, ROUND_HALF_UP

# ---------------------------------------------------------------------------
# Format constants — single source of truth.
# ---------------------------------------------------------------------------

#: Display date format used on every stamped PDF and in the Streamlit UI.
DATE_FMT_DISPLAY = "%d/%m/%Y"

#: Display datetime format used on weight slip / COA / DC stamping.
DATETIME_FMT_DISPLAY = "%d/%m/%Y %H:%M"

#: ISO datetime format used for SQL storage.
DATETIME_FMT_ISO = "%Y-%m-%d %H:%M:%S"

#: ISO date format used for SQL storage when only a date matters.
DATE_FMT_ISO = "%Y-%m-%d"


# ---------------------------------------------------------------------------
# Validation regexes — compiled once.
# ---------------------------------------------------------------------------

VEHICLE_RE = re.compile(r"^[A-Z]{2}-\d{2}-[A-Z]{1,2}-\d{1,4}$")
VEHICLE_COMPACT_RE = re.compile(r"^([A-Z]{2})(\d{2})([A-Z]{1,2})(\d{1,4})$")
INVOICE_RE = re.compile(r"^GT/(\d+)$", re.IGNORECASE)
GSTIN_RE = re.compile(r"^[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z][0-9A-Z][A-Z][0-9A-Z]$")


# ---------------------------------------------------------------------------
# Date / datetime parsing & formatting.
# ---------------------------------------------------------------------------


def parse_display_date(value: str) -> datetime:
    """Parse a ``DD/MM/YYYY`` string into a naive datetime at midnight."""
    return datetime.strptime(value.strip(), DATE_FMT_DISPLAY)


def parse_display_datetime(value: str) -> datetime:
    """Parse a ``DD/MM/YYYY HH:MM`` string into a naive datetime."""
    return datetime.strptime(value.strip(), DATETIME_FMT_DISPLAY)


def parse_iso_datetime(value: str) -> datetime:
    """Parse an ISO ``YYYY-MM-DD HH:MM:SS`` string into a naive datetime."""
    return datetime.strptime(value.strip(), DATETIME_FMT_ISO)


def fmt_display_date(dt: datetime) -> str:
    """Render a datetime as the display date ``DD/MM/YYYY``."""
    return dt.strftime(DATE_FMT_DISPLAY)


def fmt_display_time(dt: datetime) -> str:
    """Render the time portion as ``HH:MM`` (24-hour)."""
    return dt.strftime("%H:%M")


def fmt_display_datetime(dt: datetime) -> str:
    """Render a datetime as ``DD/MM/YYYY HH:MM``."""
    return dt.strftime(DATETIME_FMT_DISPLAY)


def fmt_iso_datetime(dt: datetime) -> str:
    """Render a datetime as ISO ``YYYY-MM-DD HH:MM:SS`` for SQL storage."""
    return dt.strftime(DATETIME_FMT_ISO)


def fmt_iso_date(dt: datetime) -> str:
    """Render a date as ISO ``YYYY-MM-DD`` for SQL storage."""
    return dt.strftime(DATE_FMT_ISO)


# --- backwards-compatible aliases (used by PDF stamper docstrings, etc.) ---
parse_date = parse_display_date
parse_datetime = parse_display_datetime
fmt_date = fmt_display_date
fmt_time = fmt_display_time
fmt_datetime = fmt_display_datetime


# ---------------------------------------------------------------------------
# Indian financial-year helpers.
# ---------------------------------------------------------------------------


def fy_start_year(invoice_date: datetime) -> int:
    """Start year of the Indian FY (Apr–Dec → that year; Jan–Mar → previous)."""
    return invoice_date.year if invoice_date.month >= 4 else invoice_date.year - 1


def fy_prefix(invoice_date: datetime) -> str:
    """2-digit FY-start prefix used on challan numbers."""
    return str(fy_start_year(invoice_date))[-2:]


def extract_invoice_serial(invoice_no: str) -> int:
    """Pull the integer serial from a ``GT/000000`` invoice number."""
    m = INVOICE_RE.match((invoice_no or "").strip())
    if not m:
        raise ValueError(
            "Invoice No must start with GT/ followed by digits, example GT/001030"
        )
    return int(m.group(1))


def invoice_serial_4(invoice_no: str) -> str:
    """Last-4 of the invoice serial, zero-padded — used on challans."""
    serial = extract_invoice_serial(invoice_no)
    if serial < 0:
        raise ValueError("Invoice serial cannot be negative")
    if serial > 99_999_999:
        raise ValueError("Invoice serial is unusually large")
    return f"{serial:04d}"[-4:]


def challan_no_from_invoice(invoice_no: str, invoice_date: datetime) -> str:
    """Challan number = ``<FY-prefix><last-4-of-serial>``."""
    return fy_prefix(invoice_date) + invoice_serial_4(invoice_no)


# ---------------------------------------------------------------------------
# Vehicle normalisation.
# ---------------------------------------------------------------------------


def normalize_vehicle_for_weight(value: str) -> str:
    """Normalise any common vehicle-number form to ``AA-01-BB-1234``."""
    v = (value or "").strip().upper().replace(" ", "")
    if not v:
        raise ValueError("Vehicle number cannot be blank")
    if VEHICLE_RE.match(v):
        v = v.replace("-", "")
    m = VEHICLE_COMPACT_RE.match(v.replace("-", ""))
    if not m:
        raise ValueError("Vehicle number must be like AA-01-BB-1234 or AA-01-B-123")
    numeric_part = m.group(4).zfill(4)
    return f"{m.group(1)}-{m.group(2)}-{m.group(3)}-{numeric_part}"


def vehicle_for_invoice(vehicle_no_weight: str) -> str:
    """Strip dashes from a normalised vehicle number for invoice stamping."""
    return normalize_vehicle_for_weight(vehicle_no_weight).replace("-", "")


# ---------------------------------------------------------------------------
# GSTIN check.
# ---------------------------------------------------------------------------


def is_valid_gstin(value: str) -> bool:
    """Return True if ``value`` matches the GSTIN structural pattern.

    This is a *structural* check only — it doesn't verify the check digit
    against the GSTIN algorithm; that's left for the optional ``checksum``
    helper below.
    """
    return bool(GSTIN_RE.match((value or "").strip().upper()))


# ---------------------------------------------------------------------------
# Money formatting.
# ---------------------------------------------------------------------------


def money2(value) -> Decimal:
    """Round to 2 decimals using banker-style half-up."""
    return Decimal(str(value)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def rupee_indian(amount: Decimal) -> str:
    """Format as ``₹ 12,34,567.89`` (INR symbol + Indian grouping)."""
    return "\u20b9 " + indian_number_format(amount)


def indian_number_format(amount: Decimal) -> str:
    """Group an amount in the Indian style: ``12,34,567.89``."""
    q = money2(amount)
    sign = "-" if q < 0 else ""
    q = abs(q)
    whole, frac = f"{q:.2f}".split(".")
    if len(whole) <= 3:
        grouped = whole
    else:
        last3 = whole[-3:]
        rest = whole[:-3]
        parts: list[str] = []
        while len(rest) > 2:
            parts.insert(0, rest[-2:])
            rest = rest[:-2]
        if rest:
            parts.insert(0, rest)
        grouped = ",".join(parts + [last3])
    return f"{sign}{grouped}.{frac}"


# ---------------------------------------------------------------------------
# Weight-digits and amount-to-words (Indian numbering).
# ---------------------------------------------------------------------------

_DIGIT_WORDS = {
    "0": "ZERO", "1": "ONE", "2": "TWO", "3": "THREE", "4": "FOUR",
    "5": "FIVE", "6": "SIX", "7": "SEVEN", "8": "EIGHT", "9": "NINE",
}

_ONES = [
    "", "One", "Two", "Three", "Four", "Five", "Six", "Seven", "Eight", "Nine",
    "Ten", "Eleven", "Twelve", "Thirteen", "Fourteen", "Fifteen", "Sixteen",
    "Seventeen", "Eighteen", "Nineteen",
]

_TENS = [
    "", "", "Twenty", "Thirty", "Forty", "Fifty",
    "Sixty", "Seventy", "Eighty", "Ninety",
]


def weight_digits_to_words_kg(weight: int) -> str:
    """Spell each digit of a weight, suffixed " Kg" (ChemX convention)."""
    return " ".join(_DIGIT_WORDS[d] for d in str(weight)) + " Kg"


def _two_digit_words(n: int) -> str:
    if n < 20:
        return _ONES[n]
    return (_TENS[n // 10] + (" " + _ONES[n % 10] if n % 10 else "")).strip()


def _three_digit_words(n: int) -> str:
    if n == 0:
        return ""
    if n < 100:
        return _two_digit_words(n)
    rem = n % 100
    return (
        _ONES[n // 100] + " Hundred" + (" " + _two_digit_words(rem) if rem else "")
    ).strip()


def amount_to_indian_words(amount: Decimal) -> str:
    """Convert an INR amount to words using crore / lakh / thousand grouping."""
    q = int(money2(amount).to_integral_value(rounding=ROUND_HALF_UP))
    if q == 0:
        return "Zero Only"
    parts: list[str] = []
    crore, q = divmod(q, 10_000_000)
    lakh, q = divmod(q, 100_000)
    thousand, q = divmod(q, 1_000)
    if crore:
        parts.append(_three_digit_words(crore) + " Crore")
    if lakh:
        parts.append(_three_digit_words(lakh) + " Lakh" + ("s" if lakh > 1 else ""))
    if thousand:
        parts.append(_three_digit_words(thousand) + " Thousand")
    if q:
        parts.append(_three_digit_words(q))
    return " ".join(parts).strip() + " Only"


# ---------------------------------------------------------------------------
# Address formatting — fold-excess (never silently drop content).
# ---------------------------------------------------------------------------


def split_address(address: str, max_lines: int = 2) -> list[str]:
    """Split an address into ``max_lines`` lines, preserving all content.

    Pipe-separated segments are used directly; excess folds into the last
    line, joined by ``, ``.  Free text wraps at 42 chars to match the
    stamping box in the locked templates.
    """
    if not address:
        return [""] * max_lines

    if "|" in address:
        lines = [x.strip() for x in address.split("|") if x.strip()]
    else:
        lines = textwrap.wrap(address.strip(), width=42)

    if not lines:
        return [""] * max_lines

    if len(lines) > max_lines:
        kept = lines[: max_lines - 1]
        rest = ", ".join(lines[max_lines - 1:])
        lines = kept + [rest]

    while len(lines) < max_lines:
        lines.append("")
    return lines[:max_lines]


# ---------------------------------------------------------------------------
# COA date split.
# ---------------------------------------------------------------------------

_MONTHS_FULL = [
    "", "January", "February", "March", "April", "May", "June",
    "July", "August", "September", "October", "November", "December",
]


def ordinal_suffix(day: int) -> str:
    """Return ``st``/``nd``/``rd``/``th`` for a day-of-month number."""
    if 11 <= (day % 100) <= 13:
        return "th"
    return {1: "st", 2: "nd", 3: "rd"}.get(day % 10, "th")


def coa_date_parts(dt: datetime) -> dict:
    """Split a date into the three COA template fields."""
    return {
        "coa_date_day": str(dt.day),
        "coa_date_suffix": ordinal_suffix(dt.day),
        "coa_date_month_year": f" {_MONTHS_FULL[dt.month]},{dt.year}",
    }
