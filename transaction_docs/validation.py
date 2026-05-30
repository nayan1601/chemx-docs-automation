"""Pydantic input models — the schema for everything that comes from the UI.

V9 swaps the V8 dict-based validation for a typed pydantic surface so:

* the Streamlit form, the CLI runner, and any future API share one validated
  shape;
* errors point at specific fields with friendly messages;
* downstream code can rely on types instead of guessing.

Every model here only describes the *shape* of input.  Business derivations
(RST sequence, COA random values, gross-time generation) still live in
:mod:`transaction_docs.logic`.
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator

from .utils import (
    DATE_FMT_DISPLAY,
    DATETIME_FMT_DISPLAY,
    extract_invoice_serial,
    is_valid_gstin,
    normalize_vehicle_for_weight,
)


_INVOICE_MODE = Literal["manual", "weight_tare_date"]
_DC_MODE = Literal["invoice_date", "weight_tare_date"]
_ROLE = Literal["admin", "operator", "viewer"]


# ---------------------------------------------------------------------------
# Auth-flow inputs.
# ---------------------------------------------------------------------------


class NewUserInput(BaseModel):
    """Input shape for creating or updating an auth user."""
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    username: str = Field(min_length=2, max_length=64)
    password: str = Field(min_length=8, max_length=128)
    full_name: str = Field(min_length=1, max_length=128)
    email: Optional[str] = Field(default=None, max_length=128)
    role: _ROLE = "operator"
    must_change_password: bool = False
    is_active: bool = True


class PasswordChangeInput(BaseModel):
    """Self-service password change input."""
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    current_password: str = Field(min_length=1, max_length=128)
    new_password: str = Field(min_length=8, max_length=128)
    confirm_password: str = Field(min_length=8, max_length=128)

    @field_validator("confirm_password")
    @classmethod
    def _confirm_matches(cls, v: str, info) -> str:
        if v != info.data.get("new_password"):
            raise ValueError("Password confirmation does not match new password")
        return v


# ---------------------------------------------------------------------------
# Transaction input — the main form payload.
# ---------------------------------------------------------------------------


class TransactionInput(BaseModel):
    """The fully-validated form input for one transaction.

    All datetime strings are kept in their display form (``DD/MM/YYYY`` /
    ``DD/MM/YYYY HH:MM``) because that's what the operator types and what
    appears on the stamped PDFs.  Conversion to ISO storage happens at the
    boundary in :func:`transaction_docs.logic.build_transaction`.
    """
    model_config = ConfigDict(extra="ignore", str_strip_whitespace=True)

    # --- linkage ---
    selected_party_id: str = ""
    selected_po_id: str = ""

    # --- invoice ---
    invoice_no: str
    invoice_date: str
    invoice_date_mode: _INVOICE_MODE = "manual"

    # --- delivery challan ---
    dc_date_mode: _DC_MODE = "invoice_date"

    # --- weight slip ---
    vehicle_no: str
    rst_no: str = ""
    gross_weight_kg: int = Field(gt=0)
    tare_weight_kg: int = Field(gt=0)
    tare_datetime: str

    # --- party / customer ---
    company_name: str
    party_short_name: str = ""
    company_address: str
    company_gstin: str
    company_place: str
    company_state: str
    company_state_code: str

    # --- commercials ---
    rate_per_kg: str
    gst_percent: str = "18"
    transporter: str
    transport_mode: str = "DOOR DILVERY"
    customer_po_number: str = ""
    customer_po_date: str = ""
    charges_rs: int = 0

    # --- attachment ---
    eway_bill_file: str = ""

    # --- validators -------------------------------------------------------

    @field_validator("invoice_no")
    @classmethod
    def _invoice_must_match_gt(cls, v: str) -> str:
        upper = v.strip().upper()
        extract_invoice_serial(upper)
        return upper

    @field_validator("vehicle_no")
    @classmethod
    def _vehicle_normalises(cls, v: str) -> str:
        return normalize_vehicle_for_weight(v)

    @field_validator("invoice_date")
    @classmethod
    def _invoice_date_parses(cls, v: str) -> str:
        datetime.strptime(v.strip(), DATE_FMT_DISPLAY)
        return v.strip()

    @field_validator("tare_datetime")
    @classmethod
    def _tare_datetime_parses(cls, v: str) -> str:
        datetime.strptime(v.strip(), DATETIME_FMT_DISPLAY)
        return v.strip()

    @field_validator("customer_po_date")
    @classmethod
    def _po_date_parses_if_present(cls, v: str) -> str:
        v = v.strip()
        if v:
            datetime.strptime(v, DATE_FMT_DISPLAY)
        return v

    @field_validator("company_gstin")
    @classmethod
    def _gstin_structure(cls, v: str) -> str:
        upper = v.strip().upper()
        if not is_valid_gstin(upper):
            raise ValueError(
                "GSTIN must be 15 chars: 2 digits state, 5 letters PAN-prefix, "
                "4 digits, 1 letter, 1 alphanum, 1 letter (Z), 1 alphanum."
            )
        return upper

    @field_validator("company_state_code")
    @classmethod
    def _state_code_2digits(cls, v: str) -> str:
        v = str(v).strip()
        if not v.isdigit() or not (1 <= int(v) <= 99):
            raise ValueError("State code must be a number between 1 and 99")
        return v.zfill(2)

    @field_validator("rate_per_kg")
    @classmethod
    def _rate_is_decimal(cls, v: str) -> str:
        v = v.strip()
        Decimal(v)  # raises if not a valid decimal
        return v

    @field_validator("gst_percent")
    @classmethod
    def _gst_sane(cls, v: str) -> str:
        v = v.strip()
        g = Decimal(v)
        if g < 0 or g > 50:
            raise ValueError("GST % must be between 0 and 50")
        return v

    @field_validator("charges_rs")
    @classmethod
    def _charges_nonneg(cls, v: int) -> int:
        if v < 0:
            raise ValueError("Weight slip charges cannot be negative")
        return v

    def gross_minus_tare(self) -> int:
        """Convenience: net weight derived in the model."""
        net = int(self.gross_weight_kg) - int(self.tare_weight_kg)
        if net <= 0:
            raise ValueError(
                "Gross weight must be strictly greater than tare weight"
            )
        return net

    def to_legacy_dict(self) -> dict:
        """Project to the dict shape consumed by ``logic.build_transaction``."""
        return self.model_dump()
