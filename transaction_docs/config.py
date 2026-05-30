"""Static configuration for ChemX Transaction Documents (V9.0).

Every value here is either:

* A filesystem path derived from the repo layout, or
* A locked business constant (RST rule, COA ranges, GSTIN, etc.), or
* An environment-variable override hook for values that vary per deployment.

Treat this as the LAW for every downstream module.  Never inline a literal
that's already named here — drift between this file and another caller is
how silent corruption begins.
"""

from __future__ import annotations

import os
import platform
from pathlib import Path

# ---------------------------------------------------------------------------
# Filesystem paths.
# ---------------------------------------------------------------------------

BASE_DIR = Path(__file__).resolve().parents[1]
TEMPLATE_DIR = BASE_DIR / "templates_pdf"
CONFIG_DIR = BASE_DIR / "config"
OUTPUT_DIR = BASE_DIR / "output"
LOG_DIR = BASE_DIR / "logs"
SECRETS_DIR = BASE_DIR / "secrets"
MASTER_KEY_PATH = SECRETS_DIR / "master.key"
DB_PATH = BASE_DIR / "transaction_docs.db"
FIELD_BOXES_PATH = CONFIG_DIR / "field_boxes.json"


# ---------------------------------------------------------------------------
# Session policy — applied by the Streamlit UI to inactive operators.
# ---------------------------------------------------------------------------

#: Absolute session lifetime: a successful login is good for this long,
#: after which the operator must log in again.
SESSION_TTL_SECS = int(os.environ.get("CHEMX_SESSION_TTL_SECS", str(12 * 3600)))

#: Idle timeout: the session is killed after this many seconds without any
#: page interaction.  Default is 30 minutes.
SESSION_IDLE_SECS = int(os.environ.get("CHEMX_SESSION_IDLE_SECS", str(30 * 60)))

#: How long before the idle limit we warn the operator (banner in the UI).
SESSION_IDLE_WARN_SECS = int(os.environ.get("CHEMX_SESSION_IDLE_WARN_SECS", "120"))


# ---------------------------------------------------------------------------
# E-way bill source folder.
#
# ChemX stores MIR e-way bills under a per-financial-year, per-seller path:
#     D:\MirReport\<FY>\2 - CHEMX SPECIALITY CHEMICALS\EWAYBILL
# e.g. D:\MirReport\2026-2027\2 - CHEMX SPECIALITY CHEMICALS\EWAYBILL
#
# The Indian financial year runs 1 April -> 31 March, so the default path
# auto-rolls over every April.  The folder is also admin-configurable from the
# app (Users -> Email/Folders settings), which is stored in the database and
# takes precedence over this default.  The env var overrides everything.
# ---------------------------------------------------------------------------

def current_indian_fy() -> str:
    """Return the current Indian financial year as 'YYYY-YYYY' (Apr->Mar)."""
    from datetime import date
    today = date.today()
    if today.month >= 4:                      # Apr..Dec -> FY starts this year
        return f"{today.year}-{today.year + 1}"
    return f"{today.year - 1}-{today.year}"    # Jan..Mar -> FY started last year


# The seller's own folder name inside each financial-year directory.
EWAY_SELLER_FOLDER = os.environ.get(
    "CHEMX_EWAY_SELLER_FOLDER", "2 - CHEMX SPECIALITY CHEMICALS"
)


def default_eway_folder() -> Path:
    """Compute the default e-way bill folder for the CURRENT financial year."""
    if platform.system() == "Windows":
        base = Path(r"D:\MirReport")
    else:
        base = Path.home() / "mir-reports"
    return base / current_indian_fy() / EWAY_SELLER_FOLDER / "EWAYBILL"


# Env var override (highest precedence). If unset, fall back to the FY default.
# NOTE: the UI may further override this at runtime via an app_config DB value
# (see _effective_eway_folder() in streamlit_input_form.py).
EWAY_BILL_ROOT = Path(
    os.environ.get("CHEMX_EWAY_BILL_DIR", str(default_eway_folder()))
)
# Only PDF e-way bills can be merged into the dispatch packet — PyMuPDF's
# insert_pdf() requires a PDF source.  If you receive HTML/XML/JSON e-way bills
# from the MIR portal, "Print to PDF" them in the browser first, then drop the
# PDF into the EWAYBILL folder.
EWAY_BILL_EXTENSIONS = {".pdf"}
EWAY_BILL_SCAN_LIMIT = int(os.environ.get("CHEMX_EWAY_SCAN_LIMIT", "500"))


# ---------------------------------------------------------------------------
# Locked business constants — see README "intentionally not touched".
# ---------------------------------------------------------------------------

SELLER_NAME = "ChemX Speciality Chemicals"
SELLER_GSTIN = "24AAPFC3774N1ZV"
SELLER_STATE = "GUJARAT"
SELLER_STATE_CODE = "24"
DEFAULT_SUPPLIER = "CHMX"
DEFAULT_MATERIAL = "CHEMICAL"
DEFAULT_SOURCE = "BROMINE"
DEFAULT_ITEM_DC = "Liquid Bromine (ISO)"
DEFAULT_ITEM_INVOICE = "Liquid Bromine"
DEFAULT_HSN = "28013020"
DEFAULT_UNIT = "Kg"
DEFAULT_TRANSPORT_MODE = "DOOR DILVERY"  # original spelling preserved
DEFAULT_GST_PERCENT = "18"
DEFAULT_PAYMENT_RECEIVED = "0.00"


# ---------------------------------------------------------------------------
# RST sequencing — the "49/day ± 7" rule from the README.
# ---------------------------------------------------------------------------

RST_DAILY_INCREMENT = 49
RST_JITTER_MIN = -7
RST_JITTER_MAX = 7
RST_SAME_DAY_MIN_INCREMENT = 1
RST_SAME_DAY_MAX_INCREMENT = 7
RST_RANDOM_START_MIN = 30000
RST_RANDOM_START_MAX = 99999


# ---------------------------------------------------------------------------
# Weight slip: gross/first time is 3–4 hours before tare/second time.
# ---------------------------------------------------------------------------

GROSS_MIN_MINUTES_BEFORE_TARE = 180
GROSS_MAX_MINUTES_BEFORE_TARE = 240


# ---------------------------------------------------------------------------
# PDF rendering DPIs.
# ---------------------------------------------------------------------------

DEFAULT_RENDER_DPI = 300
HIGH_REVIEW_DPI = 1200


# ---------------------------------------------------------------------------
# COA logic.  Only the four PPM result values are randomised; everything else
# is constant.  MFG datetime is random 12–15 hours before tare.
# ---------------------------------------------------------------------------

COA_MFG_MIN_HOURS_BEFORE_DISPATCH = 12
COA_MFG_MAX_HOURS_BEFORE_DISPATCH = 15

COA_RELATIVE_DENSITY_RESULT = "3.125"
COA_RELATIVE_DENSITY_SPEC = "3.125"
COA_BROMINE_RESULT = "99.98%"
COA_BROMINE_SPEC = ">99.90%"
COA_IODINE_RESULT = "<0.01%"
COA_IODINE_SPEC = "<0.01%"
COA_SULPHATE_RESULT = "<0.01%"
COA_SULPHATE_SPEC = "<0.01%"
COA_CHLORINE_SPEC = "<60 PPM"
COA_NVM_SPEC = "<150 PPM"
COA_MOISTURE_SPEC = "<30 PPM"
COA_IRON_SPEC = "<10 PPM"

COA_CHLORINE_MIN_PPM = 35
COA_CHLORINE_MAX_PPM = 55
COA_NVM_MIN_PPM = 30
COA_NVM_MAX_PPM = 120
COA_MOISTURE_MIN_PPM = 20
COA_MOISTURE_MAX_PPM = 30
COA_IRON_MIN_PPM = 1
COA_IRON_MAX_PPM = 6

# ── Scanned-look dispatch packet ──────────────────────────────────────────────
# Optional cosmetic effect: rasterize the merged dispatch packet so it looks
# like it came off a paper scanner.  Off by default; can be flipped to True
# via env var or per-transaction by the UI checkbox.
SCAN_EFFECT_DEFAULT_ENABLED = os.environ.get("CHEMX_SCAN_EFFECT_DEFAULT", "1") == "1"
SCAN_EFFECT_DPI             = int(os.environ.get("CHEMX_SCAN_EFFECT_DPI", "200"))
SCAN_EFFECT_GRAYSCALE       = os.environ.get("CHEMX_SCAN_EFFECT_COLOR", "0") != "1"
SCAN_EFFECT_MAX_ROTATION    = float(os.environ.get("CHEMX_SCAN_EFFECT_ROTATION", "0.6"))
SCAN_EFFECT_JPEG_QUALITY    = int(os.environ.get("CHEMX_SCAN_EFFECT_QUALITY", "78"))

