"""ChemX Transaction Documents — Streamlit UI (V9).

The only user-facing entry point.  Responsibilities:

* Auth gate — branded two-step login (password → TOTP) with anti-replay,
  lockout-aware messages, and a "show password" eye toggle.
* **Force-password-change blocker** — when ``must_change_password`` is set
  (first login, or after admin reset) the operator is gated on a password
  change form before any other UI loads.
* **Session policy** — absolute TTL + idle timeout, both env-configurable;
  an idle-warning banner shows ~2 min before forced sign-out.
* **Self-service password change** in the sidebar's "My account" expander.
* **Admin user management** tab (admin role only) — create / disable /
  unlock / reset users without leaving the browser.
* **Audit log viewer** tab (admin role only) — query the in-DB audit table.
* Four operational tabs: Generate / Master data / Saved data / Form rules.
* Live KPIs (net weight, taxable, grand total) during data entry.
* PDF thumbnail previews after successful generation.
* Health check via ``?health=1`` query param.

No business logic is implemented here.
"""

from __future__ import annotations

import base64
import io
import html
import os
import time
from datetime import date, datetime, time as dtime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path

import fitz
import pandas as pd
import streamlit as st

from transaction_docs import __version__ as APP_VERSION
from transaction_docs import auth
from transaction_docs import database as db
from transaction_docs.config import (
    DEFAULT_GST_PERCENT,
    default_eway_folder,
    DEFAULT_TRANSPORT_MODE,
    EWAY_BILL_EXTENSIONS,
    EWAY_BILL_ROOT,
    EWAY_BILL_SCAN_LIMIT,
    SCAN_EFFECT_DEFAULT_ENABLED,
    SESSION_IDLE_SECS,
    SESSION_IDLE_WARN_SECS,
    SESSION_TTL_SECS,
)
from transaction_docs.crypto import ensure_master_key
from transaction_docs.logging_config import audit, get_logger, setup_logging
from transaction_docs.email_sender import EmailError, is_valid_email, send_email, smtp_smoke_test
from transaction_docs.service import generate_transaction, new_error_reference
from transaction_docs.utils import (
    DATETIME_FMT_DISPLAY,
    DATE_FMT_DISPLAY,
    money2,
    normalize_vehicle_for_weight,
)

setup_logging()
log = get_logger(__name__)
db.init_db()
ensure_master_key()  # bootstrap the master key on first run + remind operator

st.set_page_config(
    page_title="ChemX Transaction Documents",
    page_icon="\U0001F9EA",
    layout="wide",
    initial_sidebar_state="expanded",
)


# ============================================================================
# Health check.
# ============================================================================


def _maybe_serve_health() -> None:
    """Render a JSON status payload INSIDE THE BROWSER when ``?health=1`` is set.

    IMPORTANT: this is NOT an HTTP probe endpoint.  Streamlit's runtime
    only executes Python after the browser establishes a WebSocket, so a
    plain ``curl http://host/?health=1`` returns the React bootstrap HTML
    (~5 KB), not this JSON.

    For HTTP monitoring (Caddy probes, UptimeRobot, etc.) use Streamlit's
    own endpoint instead:  ``GET /_stcore/health`` returns ``ok`` (HTTP 200)
    via plain HTTP without WebSocket.

    The ``?health=1`` rendering here is useful for an admin to visit the
    URL in a browser and visually confirm the version + DB status.
    """
    try:
        params = st.query_params
        if params.get("health") in ("1", "true", "yes"):
            db_ok = True
            try:
                _ = db.auth_user_count()
            except Exception:
                db_ok = False
            payload = {
                "status":  "ok" if db_ok else "degraded",
                "version": APP_VERSION,
                "ts":      datetime.now(timezone.utc).isoformat(),
                "note":    "For HTTP monitoring probes use /_stcore/health (plain HTTP).",
            }
            st.json(payload)
            st.stop()
    except Exception:  # pragma: no cover
        pass


_maybe_serve_health()


# ============================================================================
# Tiny helpers.
# ============================================================================


def _to_dt_string(d: date, t: dtime) -> str:
    return datetime.combine(d, t).strftime(DATETIME_FMT_DISPLAY)


def _to_date_string(d: date) -> str:
    return datetime.combine(d, dtime()).strftime(DATE_FMT_DISPLAY)


def _parse_iso_date_safe(s: str, fallback: date | None = None) -> date:
    try:
        return datetime.strptime(s, "%Y-%m-%d").date()
    except (TypeError, ValueError):
        return fallback or date.today()


def _safe_df(rows: list[dict]) -> pd.DataFrame:
    return pd.DataFrame(rows) if rows else pd.DataFrame()


def _download_table(label: str, rows: list[dict], filename: str) -> None:
    st.download_button(
        label,
        data=db.table_as_csv_bytes(rows),
        file_name=filename,
        mime="text/csv",
        disabled=not bool(rows),
        use_container_width=True,
    )


def _open_pdf_button(label: str, path: str) -> None:
    p = Path(path) if path else None
    if p and p.exists():
        with p.open("rb") as f:
            st.download_button(
                label, data=f, file_name=p.name,
                mime="application/pdf", use_container_width=True,
            )
    elif path:
        st.warning(f"Missing PDF file: {path}")


def _download_file_button(label: str, path: str) -> None:
    p = Path(path) if path else None
    if p and p.is_file():
        with p.open("rb") as f:
            st.download_button(
                label, data=f, file_name=p.name, use_container_width=True
            )
    elif path:
        st.warning(f"Missing file: {path}")


@st.cache_data(ttl=30, show_spinner=False)
def _eway_bill_files(root_text: str, scan_limit: int) -> list[dict]:
    MAX_SCAN_FILES = 5000
    root = Path(root_text).expanduser()
    if not root.is_dir():
        return []
    files: list[dict] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames.sort()
        for filename in sorted(filenames):
            if len(files) >= MAX_SCAN_FILES:
                break
            path = Path(dirpath) / filename
            if path.suffix.lower() not in EWAY_BILL_EXTENSIONS:
                continue
            try:
                stat = path.stat()
            except OSError:
                continue
            files.append({
                "path": str(path),
                "name": path.name,
                "relative": str(path.relative_to(root)),
                "modified_ts": stat.st_mtime,
                "modified": datetime.fromtimestamp(stat.st_mtime).strftime(
                    DATETIME_FMT_DISPLAY
                ),
                "size_kb": max(1, round(stat.st_size / 1024)),
            })
        if len(files) >= MAX_SCAN_FILES:
            break
    return sorted(files, key=lambda item: item["modified_ts"], reverse=True)[:scan_limit]


# ============================================================================
# Email helpers (V9.3+) — SMTP config + recipient picker for "Email packet".
# ============================================================================

_SMTP_KEY_HOST     = "smtp.host"
_SMTP_KEY_PORT     = "smtp.port"
_SMTP_KEY_USER     = "smtp.user"
_SMTP_KEY_PASSWORD = "smtp.password"           # encrypted at rest
_SMTP_KEY_MODE     = "smtp.mode"
_SMTP_KEY_FROM_ADDR = "smtp.from_addr"
_SMTP_KEY_FROM_NAME = "smtp.from_name"
_SMTP_KEY_REPLY_TO  = "smtp.reply_to"
_SMTP_KEY_ALWAYS_CC = "smtp.always_cc"          # comma-separated permanent CC list


def _load_smtp_config() -> dict:
    """Return SMTP settings from DB. Empty dict if not configured."""
    cfg = {
        "host":      db.get_app_config(_SMTP_KEY_HOST,      encrypted=False),
        "port":      db.get_app_config(_SMTP_KEY_PORT,      encrypted=False),
        "user":      db.get_app_config(_SMTP_KEY_USER,      encrypted=False),
        "password":  db.get_app_config(_SMTP_KEY_PASSWORD,  encrypted=True),
        "mode":      db.get_app_config(_SMTP_KEY_MODE,      encrypted=False) or "starttls",
        "from_addr": db.get_app_config(_SMTP_KEY_FROM_ADDR, encrypted=False),
        "from_name": db.get_app_config(_SMTP_KEY_FROM_NAME, encrypted=False),
        "reply_to":  db.get_app_config(_SMTP_KEY_REPLY_TO,  encrypted=False),
        "always_cc": db.get_app_config(_SMTP_KEY_ALWAYS_CC, encrypted=False),
    }
    cfg["port"] = int(cfg["port"]) if cfg["port"].isdigit() else 0
    # Parse comma-separated permanent-CC list into a clean dedup'd list
    cfg["always_cc_list"] = [
        a.strip() for a in (cfg["always_cc"] or "").split(",") if a.strip()
    ]
    return cfg


def _smtp_is_configured(cfg: dict | None = None) -> bool:
    cfg = cfg if cfg is not None else _load_smtp_config()
    return bool(cfg["host"] and cfg["port"] and cfg["from_addr"])


def _default_email_subject(values: dict) -> str:
    return f"Dispatch Packet — Invoice {values.get('invoice_no', '')}"


def _default_email_body(values: dict, actor: str) -> str:
    return (
        "Dear team,\n\n"
        "Please find attached the dispatch packet for the following consignment:\n\n"
        f"  Invoice:    {values.get('invoice_no', '')}\n"
        f"  Date:       {values.get('invoice_date', '')}\n"
        f"  Vehicle:    {values.get('vehicle_no', '')}\n"
        f"  RST No:     {values.get('rst_no', '')}\n"
        f"  Net Weight: {values.get('net_weight_kg', '')} Kg\n\n"
        "Sender: ChemX Speciality Chemicals\n"
        "GSTIN:  24AAACG8436D1ZV\n\n"
        "This is an automated message from the ChemX Transaction Documents system.\n\n"
        "Regards,\n"
        "ChemX Dispatch"
    )


def _render_email_composer(result: dict, actor: str) -> None:
    """Recipient picker + send button. Renders inside the Generate tab.

    UX rules:
      - Each contact gets TWO checkboxes side by side: To and Cc.
      - Any address listed in ``smtp.always_cc`` is shown as a banner above
        the contact list and added to every outgoing email automatically.
      - Free-form one-off recipients (To and Cc, comma-separated) can be
        added without polluting the contacts master.
    """
    smtp_cfg = _load_smtp_config()
    if not _smtp_is_configured(smtp_cfg):
        st.info(
            "Email is not configured yet. An admin can set it up in "
            "Users tab → Email (SMTP) settings.",
            icon="\u2709\ufe0f",
        )
        return

    contacts = db.list_contacts(active_only=True)
    values   = result.get("values", {})
    outputs  = result.get("outputs", {})
    inv      = values.get("invoice_no", "")

    with st.expander("\U0001F4E7  Email this dispatch packet", expanded=False):

        # ── Always-Cc banner ────────────────────────────────────────────────
        always_cc = smtp_cfg["always_cc_list"]
        if always_cc:
            st.markdown(
                "**Always Cc** (server policy):  "
                + "  ·  ".join(
                    f"<code>{html.escape(a)}</code>" for a in always_cc
                ),
                unsafe_allow_html=True,
            )
            st.caption(
                "These addresses are added to every outgoing email automatically. "
                "Change them in Users tab → Email (SMTP) settings."
            )

        # ── Contact picker: per-row To/Cc checkboxes ────────────────────────
        st.markdown("**1. Select recipients**")
        picked_to: list[dict] = []
        picked_cc: list[dict] = []

        if not contacts:
            st.info(
                "No contacts yet. Add contacts in Master data tab → Contacts.",
                icon="\U0001F4DD",
            )
        else:
            h1, h2, h3 = st.columns([6, 1, 1])
            h1.markdown("**Contact**")
            h2.markdown("**To**")
            h3.markdown("**Cc**")
            for c in contacts:
                name_html = (
                    f"**{html.escape(c['name'])}**  "
                    f"<{html.escape(c['email'])}>"
                )
                extras = " · ".join(
                    html.escape(x) for x in (
                        c.get("company") or "", c.get("role") or ""
                    ) if x
                )
                if extras:
                    name_html += f"  \u2009·\u2009  *{extras}*"
                r1, r2, r3 = st.columns([6, 1, 1])
                r1.markdown(name_html, unsafe_allow_html=True)
                t = r2.checkbox(
                    "to", value=False, label_visibility="collapsed",
                    key=f"em_to_{c['id']}_{inv}",
                )
                cc = r3.checkbox(
                    "cc", value=False, label_visibility="collapsed",
                    key=f"em_cc_{c['id']}_{inv}",
                )
                if t:
                    picked_to.append(c)
                if cc:
                    picked_cc.append(c)

        # ── Free-form one-off recipients ────────────────────────────────────
        with st.expander("Add one-off recipients (not in contacts)", expanded=False):
            extra_to = st.text_input(
                "Extra To (comma-separated)",
                value="", key=f"em_extra_to_{inv}",
                placeholder="customer1@example.com, customer2@example.com",
            )
            extra_cc = st.text_input(
                "Extra Cc (comma-separated)",
                value="", key=f"em_extra_cc_{inv}",
                placeholder="accountant@example.com",
            )

        # ── Subject + body ──────────────────────────────────────────────────
        st.markdown("**2. Subject + body**")
        subj = st.text_input(
            "Subject", value=_default_email_subject(values),
            key=f"em_subj_{inv}", max_chars=250,
        )
        body = st.text_area(
            "Body", value=_default_email_body(values, actor),
            key=f"em_body_{inv}", height=180,
        )

        # ── Attachment ──────────────────────────────────────────────────────
        st.markdown("**3. Attachment**")
        has_scanned = bool(outputs.get("package_scanned"))
        att_choice = st.radio(
            "Which packet to attach?",
            options=(
                ["Scanned look (recommended)", "Vector (text-searchable)"]
                if has_scanned else ["Vector (text-searchable)"]
            ),
            horizontal=True,
            key=f"em_att_{inv}",
        )
        att_path = (
            outputs.get("package_scanned")
            if att_choice.startswith("Scanned")
            else outputs.get("package")
        )

        # ── Assemble + dedup ────────────────────────────────────────────────
        def _csv(s: str) -> list[str]:
            return [x.strip() for x in (s or "").split(",") if x.strip()]

        def _dedup(items: list[str]) -> list[str]:
            seen: set[str] = set()
            out: list[str] = []
            for a in items:
                k = a.lower()
                if k in seen:
                    continue
                seen.add(k)
                out.append(a)
            return out

        to_addrs = _dedup([c["email"] for c in picked_to] + _csv(extra_to))
        cc_addrs = _dedup(
            [c["email"] for c in picked_cc]
            + _csv(extra_cc)
            + list(always_cc)
        )
        # Don't Cc anyone who's already in To
        to_set = {a.lower() for a in to_addrs}
        cc_addrs = [a for a in cc_addrs if a.lower() not in to_set]

        # ── Live recipient preview ──────────────────────────────────────────
        if to_addrs or cc_addrs:
            preview = ""
            if to_addrs:
                preview += "**To:**  " + ", ".join(
                    html.escape(a) for a in to_addrs
                )
            if cc_addrs:
                preview += "  \n**Cc:**  " + ", ".join(
                    html.escape(a) for a in cc_addrs
                )
            st.markdown(preview, unsafe_allow_html=True)

        # ── Send ────────────────────────────────────────────────────────────
        send_col, info_col = st.columns([1, 2])
        if send_col.button(
            "Send email", type="primary", use_container_width=True,
            key=f"em_send_{inv}",
            disabled=not to_addrs,
        ):
            try:
                log.info(
                    "email-ui: send clicked by %s | invoice=%s to=%d cc=%d attachment=%s",
                    actor, inv, len(to_addrs), len(cc_addrs),
                    Path(att_path).name if att_path else "(none)",
                )
                with st.spinner(
                    f"Sending to {len(to_addrs)} To + {len(cc_addrs)} Cc\u2026"
                ):
                    meta = send_email(
                        smtp_host=smtp_cfg["host"],
                        smtp_port=smtp_cfg["port"],
                        smtp_user=smtp_cfg["user"],
                        smtp_password=smtp_cfg["password"],
                        smtp_mode=smtp_cfg["mode"],
                        from_addr=smtp_cfg["from_addr"],
                        from_name=smtp_cfg["from_name"] or "ChemX Dispatch",
                        to_addrs=to_addrs,
                        cc_addrs=cc_addrs,
                        reply_to=smtp_cfg["reply_to"] or smtp_cfg["from_addr"],
                        subject=subj,
                        body_text=body,
                        attachments=[Path(att_path)] if att_path else [],
                        actor=actor,
                    )
                log.info(
                    "email-ui: send SUCCEEDED | invoice=%s message_id=%s elapsed_ms=%s",
                    inv, meta.get("message_id"), meta.get("elapsed_ms"),
                )
                st.success(
                    f"\u2705 Sent — To: {len(to_addrs)} | "
                    f"Cc: {len(cc_addrs)} | "
                    f"Attachment: {meta['att_bytes']:,} bytes"
                )
            except EmailError as exc:
                log.error("email-ui: send FAILED | invoice=%s | %s", inv, exc)
                st.error(f"Email send failed: {exc}")
        elif not to_addrs:
            info_col.caption(
                "Tick at least one **To** recipient (or add a one-off To "
                "address) to enable Send."
            )



def _eway_bill_label(file_info: dict) -> str:
    return (
        f"{file_info['relative']} | {file_info['modified']} | "
        f"{file_info['size_kb']} KB"
    )


def _party_from_po(po: dict | None) -> dict | None:
    if not po:
        return None
    return {
        "id": po["party_id"],
        "company_name": po["company_name"],
        "short_name": po.get("short_name") or "",
        "address": po["address"],
        "gstin": po["gstin"],
        "place": po["place"],
        "state": po["state"],
        "state_code": po["state_code"],
    }


def _party_label(p: dict) -> str:
    return f"{p['company_name']} | GSTIN: {p['gstin']}"


def _po_label(po: dict) -> str:
    age = po.get("po_age_days")
    age_txt = f" | Age: {age} days" if age is not None else ""
    po_date_display = po.get("po_date", "")
    try:
        po_date_display = datetime.strptime(po_date_display, "%Y-%m-%d").strftime("%d/%m/%Y")
    except (ValueError, TypeError):
        pass
    return (
        f"{po['po_number']} | Date: {po_date_display} | "
        f"Party: {po['company_name']} | GSTIN: {po['gstin']}{age_txt}"
    )


def _safe_normalize_vehicle(value: str) -> str | None:
    try:
        return normalize_vehicle_for_weight(value)
    except (ValueError, TypeError):
        return None


def _pdf_thumbnail_b64(path: str, dpi: int = 90) -> str | None:
    p = Path(path)
    if not p.exists():
        return None
    try:
        doc = fitz.open(p)
        try:
            page = doc[0]
            zoom = dpi / 72.0
            pix = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), alpha=False)
            return base64.b64encode(pix.tobytes("png")).decode("ascii")
        finally:
            doc.close()
    except Exception:
        log.exception("failed to render PDF thumbnail for %s", path)
        return None


def _role_badge_html(role: str) -> str:
    palette = {
        "admin": ("#fee2e2", "#991b1b"),
        "operator": ("#dbeafe", "#1e40af"),
        "viewer": ("#f1f5f9", "#475569"),
    }
    bg, fg = palette.get(role, palette["viewer"])
    return (
        f'<span style="background:{bg};color:{fg};padding:2px 10px;'
        f'border-radius:999px;font-size:0.78rem;font-weight:600;'
        f'letter-spacing:0.02em;">{role.upper()}</span>'
    )


def _initials(name: str) -> str:
    parts = [p for p in (name or "").strip().split() if p]
    if not parts:
        return "?"
    if len(parts) == 1:
        return parts[0][:2].upper()
    return (parts[0][0] + parts[-1][0]).upper()


def _maybe_decimal(value: str) -> Decimal | None:
    try:
        return Decimal(str(value).strip() or "0")
    except (InvalidOperation, ValueError):
        return None


def _now_unix() -> int:
    return int(time.time())


# ============================================================================
# Responsive CSS.
# ============================================================================



# ─────────────────────────────────────────────────────────────────────────────
# DESIGN SYSTEM
# Rules:
#  1. @import font inside <style> (not <link> — Streamlit strips link tags)
#  2. Only target Streamlit elements with KNOWN STABLE selectors
#  3. All animations live on .cx-* custom HTML only — never on Streamlit widgets
#     (Streamlit reruns reset animations → causes flashing)
#  4. No open/close div wrappers around Streamlit widgets — they don't work
#  5. st.container(border=True) for bordered cards (stable since ST 1.29)
#  6. st.columns for centering (stable always)
# ─────────────────────────────────────────────────────────────────────────────

_CSS = """
<style>
@import url('https://fonts.googleapis.com/css2?family=Inter:ital,opsz,wght@0,14..32,300..900;1,14..32,300..900&display=swap');

/* ── TOKENS ─────────────────────────────────────────────────────────────── */
:root {
  --p:      #1d4ed8;
  --p-dark: #1e40af;
  --p-lite: #dbeafe;
  --p-g:    linear-gradient(135deg,#1e3a8a,#2563eb,#3b82f6);
  --ok:     #16a34a; --ok-bg: #f0fdf4; --ok-border: #bbf7d0;
  --warn:   #d97706; --warn-bg: #fffbeb;
  --err:    #dc2626; --err-bg: #fef2f2;
  --bg:     #f8fafc;
  --card:   #ffffff;
  --card2:  #f1f5f9;
  --bdr:    #e2e8f0;
  --bdr2:   #cbd5e1;
  --tx:     #0f172a;
  --tx2:    #475569;
  --tx3:    #94a3b8;
  --r:      10px;
  --r2:     14px;
  --r3:     20px;
  --s1: 0 1px 2px rgba(0,0,0,.05);
  --s2: 0 1px 3px rgba(0,0,0,.08),0 1px 2px rgba(0,0,0,.04);
  --s3: 0 4px 12px rgba(0,0,0,.10),0 2px 4px rgba(0,0,0,.05);
  --s4: 0 10px 30px rgba(0,0,0,.12),0 4px 8px rgba(0,0,0,.06);
  --s5: 0 20px 50px rgba(0,0,0,.14),0 8px 20px rgba(0,0,0,.07);
  --ring: 0 0 0 3px rgba(37,99,235,.25);
  --t: 180ms cubic-bezier(.4,0,.2,1);
  --t-bounce: 280ms cubic-bezier(.34,1.56,.64,1);
}

/* ── GLOBAL FONT ─────────────────────────────────────────────────────────── */
*,:before,:after { box-sizing:border-box; }
html,body,[class*="css"],
.stApp,.stMarkdown,.element-container,
button,input,select,textarea {
  font-family:'Inter',system-ui,-apple-system,sans-serif !important;
  font-feature-settings:'cv02','cv03','cv04';
  -webkit-font-smoothing:antialiased;
  text-rendering:optimizeLegibility;
}

/* ── STREAMLIT LAYOUT ────────────────────────────────────────────────────── */
.stApp { background:var(--bg) !important; }
.block-container {
  max-width:1240px !important;
  padding:1.25rem 1.5rem 3rem !important;
}
/* Remove Streamlit's default top padding gap */
.stApp > .stAppViewContainer > section > .block-container { padding-top:1rem !important; }

/* ── STREAMLIT FORM CARD ─────────────────────────────────────────────────── */
/* Only use border-radius + subtle shadow — don't touch colors */
div[data-testid="stForm"] {
  border-radius:var(--r2) !important;
  border:1px solid var(--bdr) !important;
  padding:1.25rem !important;
  box-shadow:var(--s1) !important;
  background:var(--card) !important;
}

/* ── BORDERED CONTAINER (st.container(border=True)) ─────────────────────── */
div[data-testid="stVerticalBlockBorderWrapper"] {
  border-radius:var(--r2) !important;
  border:1px solid var(--bdr) !important;
  box-shadow:var(--s2) !important;
  background:var(--card) !important;
}

/* ── INPUTS ──────────────────────────────────────────────────────────────── */
.stTextInput input, .stNumberInput input,
.stDateInput input, .stTimeInput input, textarea {
  border-radius:var(--r) !important;
  font-size:15px !important;
  min-height:42px !important;
  transition: border-color var(--t), box-shadow var(--t) !important;
}
.stTextInput input:focus, .stNumberInput input:focus,
.stDateInput input:focus, textarea:focus {
  border-color:var(--p) !important;
  box-shadow:var(--ring) !important;
  outline:none !important;
}
.stTextInput label,.stNumberInput label,.stDateInput label,
.stTimeInput label,.stSelectbox label,.stTextArea label,
.stRadio legend,.stCheckbox label p { font-weight:500 !important; font-size:13.5px !important; }

/* ── BUTTONS ─────────────────────────────────────────────────────────────── */
.stButton > button, .stFormSubmitButton > button, .stDownloadButton > button {
  border-radius:var(--r) !important;
  font-weight:600 !important;
  font-size:14px !important;
  letter-spacing:.01em !important;
  transition:transform var(--t),box-shadow var(--t),filter var(--t) !important;
}
.stButton > button:hover, .stFormSubmitButton > button:hover,
.stDownloadButton > button:hover {
  transform:translateY(-1px) !important;
  box-shadow:var(--s3) !important;
  filter:brightness(1.04) !important;
}
.stButton > button:active, .stFormSubmitButton > button:active,
.stDownloadButton > button:active {
  transform:translateY(0) !important;
  box-shadow:var(--s1) !important;
}
button[kind="primary"] {
  background:var(--p-g) !important;
  border:none !important;
  color:#fff !important;
  box-shadow:var(--s2) !important;
}
button[kind="primary"]:hover { filter:brightness(1.08) !important; }

/* ── TABS ────────────────────────────────────────────────────────────────── */
.stTabs [data-baseweb="tab-list"] {
  gap:.2rem;
  padding-bottom:0;
  border-bottom:1.5px solid var(--bdr);
}
.stTabs [data-baseweb="tab"] {
  padding:.5rem 1rem !important;
  border-radius:var(--r) var(--r) 0 0;
  font-weight:500;
  font-size:14px;
  transition:background var(--t),color var(--t);
}
.stTabs [data-baseweb="tab"]:hover { background:var(--card2); }
.stTabs [data-baseweb="tab"][aria-selected="true"] {
  color:var(--p) !important;
  font-weight:700;
}
.stTabs [data-baseweb="tab-highlight"] {
  background:var(--p) !important;
  height:2px !important;
  border-radius:2px;
}

/* ── SIDEBAR ─────────────────────────────────────────────────────────────── */
[data-testid="stSidebar"] { background:var(--card) !important; border-right:1px solid var(--bdr); }
[data-testid="stSidebar"] .stMarkdown { font-size:.9rem; }

/* ── METRICS ─────────────────────────────────────────────────────────────── */
[data-testid="stMetric"] {
  border-radius:var(--r) !important;
  border:1px solid var(--bdr) !important;
  background:var(--card) !important;
  padding:.75rem 1rem !important;
  box-shadow:var(--s1) !important;
  transition:transform var(--t),box-shadow var(--t) !important;
}
[data-testid="stMetric"]:hover { transform:translateY(-2px) !important; box-shadow:var(--s3) !important; }

/* ── EXPANDER ────────────────────────────────────────────────────────────── */
[data-testid="stExpander"] {
  border:1px solid var(--bdr) !important;
  border-radius:var(--r2) !important;
  background:var(--card) !important;
  box-shadow:var(--s1) !important;
}
[data-testid="stExpander"] summary { font-weight:500 !important; }

/* ── ALERTS ──────────────────────────────────────────────────────────────── */
[data-testid="stAlert"] {
  border-radius:var(--r) !important;
}

/* ── DATAFRAME ────────────────────────────────────────────────────────────── */
[data-testid="stDataFrame"] {
  border-radius:var(--r2) !important;
  border:1px solid var(--bdr) !important;
  overflow:hidden !important;
  box-shadow:var(--s1) !important;
}

/* ── CUSTOM ANIMATIONS (only on .cx-* elements we inject) ─────────────────
   These never re-render from Streamlit, so animations are safe here.     */
@keyframes cx-up   { from{opacity:0;transform:translateY(8px)} to{opacity:1;transform:none} }
@keyframes cx-in   { from{opacity:0;transform:scale(.96)} to{opacity:1;transform:none} }
@keyframes cx-pop  { 0{transform:scale(0);opacity:0} 60%{transform:scale(1.15)} 100%{transform:scale(1);opacity:1} }
@keyframes cx-spin { to{transform:rotate(360deg)} }
@keyframes cx-shim { 0%{background-position:-200% 0} 100%{background-position:200% 0} }
@keyframes cx-pulse {
  0%,100%{box-shadow:0 0 0 0 rgba(37,99,235,.4)}
  60%{box-shadow:0 0 0 10px rgba(37,99,235,0)}
}

@media(prefers-reduced-motion:reduce){
  *,*::before,*::after{animation-duration:.01ms!important;transition-duration:.01ms!important}
}

/* ── CX HERO ─────────────────────────────────────────────────────────────── */
.cx-hero {
  display:flex;align-items:center;gap:.9rem;
  padding:.35rem 0 1rem;
  border-bottom:1px solid var(--bdr);
  margin-bottom:1.25rem;
}
.cx-mark {
  width:46px;height:46px;border-radius:12px;flex-shrink:0;
  background:var(--p-g);
  color:#fff;display:flex;align-items:center;justify-content:center;
  font-weight:800;font-size:1.2rem;letter-spacing:-.02em;
  box-shadow:var(--s3),inset 0 1px 0 rgba(255,255,255,.18);
  transition:transform var(--t-bounce);
  animation:cx-up .4s ease both;
}
.cx-hero:hover .cx-mark{transform:rotate(-5deg) scale(1.07)}
.cx-title {
  font-size:1.32rem;font-weight:800;letter-spacing:-.02em;color:var(--tx);
  animation:cx-up .4s .04s ease both;
}
.cx-sub {
  font-size:.82rem;color:var(--tx2);margin-top:1px;
  animation:cx-up .4s .08s ease both;
}

/* ── CX LOGIN HEADER ─────────────────────────────────────────────────────── */
.cx-lh { text-align:center;padding:1.5rem 0 .75rem; }
.cx-lh h2 {
  font-size:1.6rem;font-weight:800;letter-spacing:-.025em;
  background:var(--p-g);-webkit-background-clip:text;
  -webkit-text-fill-color:transparent;background-clip:text;
  margin:0 0 .35rem;
  animation:cx-in .35s ease both;
}
.cx-lh p { font-size:.9rem;color:var(--tx2);margin:0; }

/* ── CX STEPPER ──────────────────────────────────────────────────────────── */
.cx-steps {
  display:flex;align-items:center;justify-content:center;
  gap:.5rem;margin:.75rem 0 1rem;
}
.cx-step {
  display:flex;align-items:center;gap:.35rem;
  padding:.3rem .85rem;border-radius:999px;
  font-size:.82rem;font-weight:600;
  background:var(--card2);color:var(--tx2);
  transition:all var(--t);
}
.cx-step.on {
  background:var(--p-g);color:#fff;
  box-shadow:var(--s2);
  animation:cx-pulse 2.2s ease infinite;
}
.cx-step-num {
  width:18px;height:18px;border-radius:50%;
  background:rgba(255,255,255,.25);
  display:flex;align-items:center;justify-content:center;
  font-size:.7rem;font-weight:700;flex-shrink:0;
}
.cx-step-div { color:var(--tx3);font-size:.9rem; }

/* ── CX USER CARD ────────────────────────────────────────────────────────── */
.cx-user {
  display:flex;align-items:center;gap:.65rem;
  padding:.8rem;border-radius:var(--r2);
  border:1px solid var(--bdr);background:var(--card);
  box-shadow:var(--s1);margin-bottom:.75rem;
}
.cx-av {
  width:40px;height:40px;border-radius:50%;flex-shrink:0;
  background:var(--p-g);color:#fff;
  display:flex;align-items:center;justify-content:center;
  font-weight:700;font-size:.9rem;
  box-shadow:var(--s1),inset 0 1px 0 rgba(255,255,255,.2);
}
.cx-uname { font-weight:600;font-size:.95rem;color:var(--tx); }
.cx-umeta { font-size:.75rem;color:var(--tx2);margin-top:2px; }
.cx-badge {
  display:inline-block;padding:1px 8px;border-radius:999px;
  font-size:.7rem;font-weight:700;letter-spacing:.04em;line-height:1.6;
  vertical-align:middle;
}
.cx-ba { background:#fee2e2;color:#991b1b; }
.cx-bo { background:#dbeafe;color:#1e40af; }
.cx-bv { background:#f1f5f9;color:#475569; }

/* ── CX KPI ROW ──────────────────────────────────────────────────────────── */
.cx-kpis {
  display:grid;gap:.6rem;margin:.5rem 0 .8rem;
  grid-template-columns:repeat(3,1fr);
}
.cx-kpi {
  padding:.7rem .85rem;border-radius:var(--r2);
  border:1px solid var(--bdr);background:var(--card);
  box-shadow:var(--s1);
  transition:transform var(--t),box-shadow var(--t),border-color var(--t);
}
.cx-kpi:hover{transform:translateY(-2px);box-shadow:var(--s3);border-color:var(--p-lite)}
.cx-kl {
  font-size:.68rem;font-weight:600;letter-spacing:.07em;
  text-transform:uppercase;color:var(--tx3);margin-bottom:3px;
}
.cx-kv {
  font-size:1.15rem;font-weight:700;color:var(--tx);
  font-variant-numeric:tabular-nums;
}

/* ── CX SUCCESS ──────────────────────────────────────────────────────────── */
.cx-ok {
  display:flex;align-items:center;gap:.85rem;
  padding:.9rem 1.1rem;border-radius:var(--r2);
  background:linear-gradient(135deg,var(--ok-bg),var(--card));
  border:1px solid var(--ok-border);box-shadow:var(--s3);
  margin:.6rem 0 .9rem;
  animation:cx-up .4s var(--t-bounce) both;
}
.cx-ok-ic {
  width:44px;height:44px;border-radius:50%;flex-shrink:0;
  background:var(--ok);color:#fff;
  display:flex;align-items:center;justify-content:center;
  box-shadow:0 0 0 6px rgba(22,163,74,.12);
  animation:cx-pop .5s var(--t-bounce) both;
}
.cx-ok-b { flex:1;min-width:0; }
.cx-ok-t { font-size:1rem;font-weight:700;color:var(--tx); }
.cx-ok-m { font-size:.83rem;color:var(--tx2);margin-top:2px;font-variant-numeric:tabular-nums; }
.cx-ok-m b { color:var(--tx);font-weight:600; }

/* ── CX THUMBNAILS ───────────────────────────────────────────────────────── */
.cx-thumbs {
  display:grid;gap:.7rem;
  grid-template-columns:repeat(auto-fill,minmax(170px,1fr));
  margin:.5rem 0;
}
.cx-thumb {
  border:1px solid var(--bdr);border-radius:var(--r2);
  padding:.55rem;background:var(--card);text-align:center;
  box-shadow:var(--s1);
  transition:transform var(--t),box-shadow var(--t);
}
.cx-thumb:hover{transform:translateY(-3px) scale(1.015);box-shadow:var(--s4)}
.cx-thumb img{width:100%;border-radius:var(--r);display:block;background:#f8fafc}
.cx-thumb-n{font-size:.78rem;font-weight:600;color:var(--tx);margin-top:.35rem}

/* ── CX SKELETON ─────────────────────────────────────────────────────────── */
.cx-sk {
  background:linear-gradient(90deg,var(--card2) 25%,var(--bdr) 50%,var(--card2) 75%);
  background-size:200% 100%;animation:cx-shim 1.3s linear infinite;
  border-radius:var(--r);
}

/* ── RESPONSIVE ──────────────────────────────────────────────────────────── */
@media(max-width:640px){
  .block-container{padding:.75rem .85rem 2rem !important}
  .cx-kpis{grid-template-columns:1fr 1fr}
  .cx-thumbs{grid-template-columns:1fr 1fr}
  .stTabs [data-baseweb="tab-list"]{overflow-x:auto;-webkit-overflow-scrolling:touch}
  .stTabs [data-baseweb="tab"]{white-space:nowrap;padding:.45rem .7rem!important}
  .stButton>button,.stFormSubmitButton>button,.stDownloadButton>button{
    width:100%!important;min-height:46px!important}
}
@media(max-width:400px){
  .cx-kpis{grid-template-columns:1fr}
  .cx-title{font-size:1.1rem}
}
@media(min-width:1024px){
  .cx-kpis{grid-template-columns:repeat(4,1fr)}
}
@media print{
  [data-testid="stSidebar"],[data-baseweb="tab-list"]{display:none!important}
}
</style>
"""


def inject_css() -> None:
    st.markdown(_CSS, unsafe_allow_html=True)


# ─────────────────────────────────────────────────────────────────────────────
# SMALL HTML HELPERS
# ─────────────────────────────────────────────────────────────────────────────

def _badge(role: str) -> str:
    cls = {"admin": "cx-ba", "operator": "cx-bo"}.get(role.lower(), "cx-bv")
    return f'<span class="cx-badge {cls}">{role.upper()}</span>'


def _initials(name: str) -> str:
    parts = [p for p in (name or "").split() if p]
    if not parts:
        return "?"
    return (parts[0][0] + parts[-1][0]).upper() if len(parts) > 1 else parts[0][:2].upper()


# ─────────────────────────────────────────────────────────────────────────────
# SIDEBAR USER CARD
# ─────────────────────────────────────────────────────────────────────────────

def _sidebar_user_card() -> None:
    user      = st.session_state.get("auth_user") or {}
    full_name = user.get("full_name") or user.get("username") or "User"
    role      = (user.get("role") or "viewer").lower()
    username  = user.get("username", "")

    # HTML-escape every dynamic value before injecting into unsafe HTML.
    # Even though usernames pass through normalize_username() (which only
    # accepts safe characters via NFKC + casefold), full_name is admin-supplied
    # free text and must be escaped to prevent stored XSS.
    fn_safe   = html.escape(full_name)
    un_safe   = html.escape(username)
    init_safe = html.escape(_initials(full_name))

    with st.sidebar:
        st.markdown(
            f'<div class="cx-user">'
            f'  <div class="cx-av">{init_safe}</div>'
            f'  <div>'
            f'    <div class="cx-uname">{fn_safe}</div>'
            f'    <div class="cx-umeta">@{un_safe}&nbsp;&nbsp;{_badge(role)}</div>'
            f'  </div>'
            f'</div>',
            unsafe_allow_html=True,
        )
        if st.button("Sign out", use_container_width=True, key="btn_logout"):
            _logout_session("user_logout")
            st.rerun()
        with st.expander("My account"):
            _render_password_change_form("self")


def _render_password_change_form(prefix: str) -> None:
    user = st.session_state.get("auth_user") or {}
    st.caption(f"Min {auth.MIN_PASSWORD_LEN} chars · upper + lower + digit + symbol (≥3)")
    with st.form(f"{prefix}_pw_form"):
        cur     = st.text_input("Current password",       type="password", key=f"{prefix}_c")
        new     = st.text_input("New password",           type="password", key=f"{prefix}_n")
        confirm = st.text_input("Confirm new password",   type="password", key=f"{prefix}_k")
        submit  = st.form_submit_button("Update password", use_container_width=True)
    if submit:
        if new != confirm:
            st.error("Passwords don't match.")
        else:
            try:
                auth.change_own_password(int(user["id"]), cur, new)
                _logout_session("password_changed")
                st.success("Updated — please sign in again.")
                time.sleep(1)
                st.rerun()
            except ValueError as exc:
                st.error(str(exc))


# ─────────────────────────────────────────────────────────────────────────────
# SESSION ENFORCEMENT
# ─────────────────────────────────────────────────────────────────────────────

def _logout_session(reason: str = "user_logout") -> None:
    user = st.session_state.get("auth_user") or {}
    username = user.get("username", "")
    if username:
        log.info("session ended: username=%s reason=%s", username, reason)
    for k in ("auth_stage", "auth_username", "auth_user", "auth_ok",
              "submitting", "last_result",
              "session_started_at", "session_last_active_at"):
        st.session_state.pop(k, None)


def _enforce_session_policy() -> None:
    if not st.session_state.get("auth_ok"):
        return
    now     = _now_unix()
    started = st.session_state.get("session_started_at", now)
    last    = st.session_state.get("session_last_active_at", now)
    if now - started > SESSION_TTL_SECS:
        _logout_session("ttl_exceeded")
        st.warning("Session expired — please sign in again.")
        st.rerun()
    if now - last > SESSION_IDLE_SECS:
        _logout_session("idle_timeout")
        st.warning("Signed out due to inactivity.")
        st.rerun()
    if now - last > (SESSION_IDLE_SECS - SESSION_IDLE_WARN_SECS):
        st.warning("You'll be signed out soon due to inactivity.", icon="⏱️")
    st.session_state["session_last_active_at"] = now


# ─────────────────────────────────────────────────────────────────────────────
# AUTH — LOGIN + FORCE-CHANGE (st.columns centering, st.container(border=True))
# ─────────────────────────────────────────────────────────────────────────────

def require_login() -> bool:
    """Two-step auth gate.  Returns True when the user is authenticated."""
    if st.session_state.get("auth_ok"):
        user = st.session_state.get("auth_user") or {}
        if int(user.get("must_change_password", 0)):
            _render_force_password_change(user)
            st.stop()
        _sidebar_user_card()
        _enforce_session_policy()
        return True

    # ── centre content ──────────────────────────────────────────────────────
    _, mid, _ = st.columns([1, 2, 1])

    if db.auth_user_count() == 0:
        with mid:
            st.markdown(
                '<div class="cx-lh">'
                '<h2>Welcome to ChemX</h2>'
                '<p>No users exist yet. Create the first admin:</p>'
                '</div>',
                unsafe_allow_html=True,
            )
            with st.container(border=True):
                st.code(
                    "python setup_auth_user.py "
                    "--username admin --full-name 'Administrator' "
                    "--role admin --force-change",
                    language="bash",
                )
        st.stop()

    stage = st.session_state.setdefault("auth_stage", "password")

    with mid:
        # ── gradient title + stepper ────────────────────────────────────────
        p_cls = "cx-step on" if stage == "password" else "cx-step"
        t_cls = "cx-step on" if stage == "totp"     else "cx-step"
        st.markdown(
            '<div class="cx-lh">'
            '<h2>ChemX Login</h2>'
            '<p>Username · Password · Authenticator code</p>'
            f'<div class="cx-steps">'
            f'  <div class="{p_cls}"><div class="cx-step-num">1</div> Password</div>'
            f'  <div class="cx-step-div">›</div>'
            f'  <div class="{t_cls}"><div class="cx-step-num">2</div> 2FA</div>'
            f'</div>'
            '</div>',
            unsafe_allow_html=True,
        )

        # ── card ────────────────────────────────────────────────────────────
        with st.container(border=True):
            if stage == "password":
                with st.form("form_pw", clear_on_submit=False):
                    username = st.text_input("Username", autocomplete="username",
                                             placeholder="your.name")
                    show     = st.checkbox("Show password", key="chk_show")
                    password = st.text_input(
                        "Password",
                        type="default" if show else "password",
                        autocomplete="current-password",
                    )
                    go = st.form_submit_button(
                        "Continue →", type="primary", use_container_width=True
                    )
                if go:
                    u = auth.authenticate_password(username, password)
                    if u:
                        st.session_state.update(
                            auth_user=u, auth_username=u["username"], auth_stage="totp"
                        )
                        st.rerun()
                    else:
                        st.error("Invalid username or password, or account is locked.")

            else:
                uname = st.session_state.get("auth_username", "")
                st.info(f"Enter the 6-digit code for **{uname}**.", icon="🔐")
                with st.form("form_otp", clear_on_submit=True):
                    code = st.text_input(
                        "Authenticator code",
                        max_chars=8, placeholder="1 2 3 4 5 6",
                        autocomplete="one-time-code",
                    )
                    c1, c2 = st.columns(2)
                    go   = c1.form_submit_button("Verify ✓", type="primary",
                                                  use_container_width=True)
                    back = c2.form_submit_button("← Back",   use_container_width=True)

                if back:
                    for k in ("auth_stage", "auth_username", "auth_user"):
                        st.session_state.pop(k, None)
                    st.rerun()

                if go:
                    u = st.session_state.get("auth_user")
                    if u and auth.authenticate_totp(u, code):
                        now = _now_unix()
                        st.session_state.update(
                            auth_ok=True,
                            session_started_at=now,
                            session_last_active_at=now,
                        )
                        st.rerun()
                    else:
                        st.error("Wrong code — check your authenticator app.")

    st.stop()


def _render_force_password_change(user: dict) -> None:
    _, mid, _ = st.columns([1, 2, 1])
    with mid:
        st.markdown(
            '<div class="cx-lh">'
            '<h2>Set new password</h2>'
            '<p>Your admin has requested a password change before continuing.</p>'
            '</div>',
            unsafe_allow_html=True,
        )
        with st.container(border=True):
            with st.form("form_force_pw"):
                cur     = st.text_input("Temporary password",   type="password")
                new     = st.text_input("New password",         type="password")
                confirm = st.text_input("Confirm new password", type="password")
                st.caption(
                    f"Min {auth.MIN_PASSWORD_LEN} chars · "
                    "include uppercase, lowercase, digit and symbol (at least 3 of 4)"
                )
                go = st.form_submit_button(
                    "Update & continue", type="primary", use_container_width=True
                )
            if go:
                if new != confirm:
                    st.error("Passwords don't match.")
                else:
                    try:
                        auth.change_own_password(int(user["id"]), cur, new)
                        _logout_session("forced_pw_change")
                        st.success("Password updated — please sign in.")
                        time.sleep(1)
                        st.rerun()
                    except ValueError as exc:
                        st.error(str(exc))


def render_hero() -> None:
    st.markdown(
        '<div class="cx-hero">'
        '<div class="cx-mark">CX</div>'
        '<div>'
        '<div class="cx-title">ChemX Transaction Documents</div>'
        f'<div class="cx-sub">v{APP_VERSION} &nbsp;·&nbsp; '
        'Locked templates &nbsp;·&nbsp; SQLite master data &nbsp;·&nbsp; '
        'Dispatch packet PDF</div>'
        '</div>'
        '</div>',
        unsafe_allow_html=True,
    )


# ============================================================================
# Error rendering (admin-only traceback).
# ============================================================================


def render_error(exc: Exception, error_id: str) -> None:
    msg = str(exc).strip().splitlines()[0] if str(exc).strip() else type(exc).__name__
    st.error(f"Document generation failed: {msg}\n\nReference: `{error_id}`")
    role = (st.session_state.get("auth_user") or {}).get("role", "")
    if role == "admin":
        with st.expander("Show technical details (admin only)"):
            st.exception(exc)


# ============================================================================
# Render the page.
# ============================================================================

inject_css()
require_login()
render_hero()

current_user = st.session_state.get("auth_user") or {}
current_username = current_user.get("username", "")
is_admin = (current_user.get("role") == "admin")

with st.sidebar:
    st.markdown("### System")
    with st.expander("Paths & status", expanded=False):
        st.write("Database:")
        st.code(str(db.DB_PATH))
        st.write("Output folder:")
        st.code("output/")
        st.write("E-way bill source:")
        st.code(str(EWAY_BILL_ROOT))
        st.write(
            f"Session: TTL {SESSION_TTL_SECS//60} min · "
            f"idle {SESSION_IDLE_SECS//60} min"
        )

# Build tab list — admin sees extra tabs.
operator_tabs = ["Generate", "Master data", "Saved data", "Form rules"]
admin_tabs = ["Users", "Audit log"] if is_admin else []
tab_labels = operator_tabs + admin_tabs
tabs = st.tabs(tab_labels)

idx = 0
tab_generate = tabs[idx]
idx += 1
tab_masters = tabs[idx]
idx += 1
tab_data = tabs[idx]
idx += 1
tab_help = tabs[idx]
idx += 1
tab_users = tabs[idx] if is_admin else None
if is_admin:
    idx += 1
tab_audit = tabs[idx] if is_admin else None


# -- Generate ----------------------------------------------------------------

with tab_generate:
    vals = db.dropdown_values()
    parties = vals["parties"]
    vehicles = vals["vehicles"]
    transporters = vals["transporters"]

    st.subheader("Generate complete transaction set")
    st.write(
        "Pick a party to filter its POs, or pick a PO to derive the party. "
        "Both fields stay editable for manual/new entries."
    )

    st.markdown("### A. Party / PO lookup from database")
    c_lookup_1, c_lookup_2, c_lookup_3 = st.columns([1.4, 1, 1])

    party_options = ["Manual / New Party"] + [_party_label(p) for p in parties]
    selected_party_label = c_lookup_1.selectbox(
        "Party first — optional",
        party_options,
        help="If selected, the PO dropdown narrows to this party's POs only.",
    )
    selected_party = None
    if selected_party_label != "Manual / New Party":
        selected_party = parties[party_options.index(selected_party_label) - 1]

    include_older_po = c_lookup_2.checkbox(
        "Show PO older than 90 days", value=False,
        help="Default is last 90 days only.",
    )
    po_party_id = int(selected_party["id"]) if selected_party else None
    po_rows = db.purchase_orders_for_form(
        days=90, party_id=po_party_id, include_older=include_older_po
    )
    c_lookup_3.metric("PO options loaded", len(po_rows))

    po_options = ["Manual / New PO"] + [_po_label(po) for po in po_rows]
    selected_po_label = st.selectbox(
        "Existing PO — last 90 days by default", po_options,
        help="Label shows PO number, date, party, and GSTIN for precise selection.",
    )
    selected_po = None
    if selected_po_label != "Manual / New PO":
        selected_po = po_rows[po_options.index(selected_po_label) - 1]

    final_party = _party_from_po(selected_po) if selected_po else selected_party
    if selected_po:
        po_date_disp = datetime.strptime(
            selected_po['po_date'], "%Y-%m-%d"
        ).strftime("%d/%m/%Y")
        st.success(
            f"PO selected: {selected_po['po_number']} dated {po_date_disp}. "
            f"Party derived: {selected_po['company_name']} / "
            f"{selected_po['gstin']}"
        )
    elif selected_party:
        st.info(
            f"Party selected: {selected_party['company_name']}. "
            "PO dropdown is filtered to this party."
        )
    else:
        st.warning("No party/PO selected — enter a new party manually below.")

    default_party_key = f"p{final_party['id']}" if final_party else "manual"
    default_po_key = f"po{selected_po['po_id']}" if selected_po else "po_manual"

    st.markdown("### B. E-way bill from MIR report folder")
    _eway_root = db.get_eway_folder()
    st.caption(
        "Optional: select the e-way bill MIR already generated, from "
        f"`{_eway_root}`. Subfolders are scanned automatically. "
        "(Admins can change this folder in the Users tab.)"
    )
    if st.button("Refresh e-way bill list", use_container_width=False):
        _eway_bill_files.clear()
    eway_files = _eway_bill_files(str(_eway_root), EWAY_BILL_SCAN_LIMIT)
    eway_bill_file = ""
    if Path(_eway_root).is_dir():
        eway_col_1, eway_col_2 = st.columns([3, 1])
        eway_options = (
            ["No e-way bill selected"] + [_eway_bill_label(f) for f in eway_files]
        )
        selected_eway_label = eway_col_1.selectbox(
            "E-way bill file", eway_options,
            help="Newest files first. Refresh after a new MIR run.",
        )
        eway_col_2.metric("E-way files found", len(eway_files))
        if selected_eway_label != "No e-way bill selected":
            selected_eway = eway_files[eway_options.index(selected_eway_label) - 1]
            eway_bill_file = selected_eway["path"]
            st.success(f"Selected: {selected_eway['relative']}")
            _download_file_button(
                "Preview / Download selected e-way bill", eway_bill_file
            )
        elif not eway_files:
            st.info("MIR folder is available, but no supported files found yet.")
    else:
        st.warning(
            f"MIR report folder not found: `{_eway_root}`. "
            "An admin can set the correct folder in the Users tab "
            "(Folders settings), or create this folder on the server."
        )

    # ── Scanned-look toggle ──────────────────────────────────────────────────
    scan_col_1, scan_col_2 = st.columns([3, 1])
    scan_packet = scan_col_1.checkbox(
        "Generate scanned-look version of the dispatch packet",
        value=SCAN_EFFECT_DEFAULT_ENABLED,
        help=(
            "Adds ~3–5 seconds.  Produces an extra "
            "`DISPATCH_PACKET_<inv>_SCANNED.pdf` alongside the regular one — "
            "rasterized, grayscale, slight rotation, JPEG-encoded.  "
            "Looks like a paper scan.  Not text-searchable (intentional)."
        ),
    )
    scan_dpi = scan_col_2.selectbox(
        "Scan DPI",
        options=[150, 200, 300],
        index=1,
        disabled=not scan_packet,
        help="200 = realistic office scan.  300 = sharper, ~2× file size + time.",
    )

    with st.form("generate_transaction_form"):
        st.markdown("### 1. Invoice")
        c1, c2, c3, c4 = st.columns([1.2, 1, 1, 1])
        invoice_no = c1.text_input(
            "Invoice No", value="GT/", help="Prefix GT/ is compulsory."
        ).strip().upper()
        match_invoice_to_tare = c2.checkbox(
            "Invoice date = weight slip second date", value=False
        )
        invoice_date_d = c3.date_input(
            "Invoice Date", value=date.today(),
            format="DD/MM/YYYY", disabled=match_invoice_to_tare,
        )
        gst_percent = c4.text_input("GST %", value=DEFAULT_GST_PERCENT)

        st.markdown("### 2. Weight Slip")
        c1, c2, c3, c4 = st.columns([1.1, 1.1, 1, 1])
        existing_vehicle = c1.selectbox("Existing Vehicle", [""] + vehicles)
        vehicle_no_input = c2.text_input(
            "Vehicle No", value=existing_vehicle or "",
        )
        rst_no = c3.text_input(
            "RST No", value="",
            help="Blank = auto-generate from last saved RST + date.",
        )
        tare_date_d = c4.date_input(
            "Second/Tare Date", value=date.today(), format="DD/MM/YYYY"
        )
        c5, c6, c7 = st.columns([1, 1, 1])
        tare_time_t = c5.time_input(
            "Second/Tare Time", value=dtime(17, 30), step=60
        )
        gross_weight_kg = int(c6.number_input(
            "Gross Weight Kg", min_value=1, value=35690, step=1
        ))
        tare_weight_kg = int(c7.number_input(
            "Tare Weight Kg", min_value=1, value=17590, step=1,
            max_value=max(1, gross_weight_kg - 1),
        ))
        net_weight_kg = int(gross_weight_kg) - int(tare_weight_kg)
        if net_weight_kg <= 0:
            st.error("Net weight is invalid. Gross must be greater than tare.")
        else:
            st.success(f"Net Weight = {net_weight_kg} Kg")

        st.markdown("### 3. Delivery Challan")
        dc_date_mode_label = st.radio(
            "Delivery Challan Date",
            ["Same as invoice date", "Same as weight slip second date"],
            horizontal=True,
        )
        st.caption("Delivery Challan time is always the weight-slip second/tare time.")

        st.markdown("### 4. Party / Customer")
        party_disabled = bool(selected_po)
        c1, c2 = st.columns([2, 1])
        company_name = c1.text_input(
            "Company Name",
            value=(final_party["company_name"] if final_party else ""),
            disabled=party_disabled,
            key=f"company_name_{default_party_key}_{default_po_key}",
        )
        party_short_name = c2.text_input(
            "Weight Slip Party Short Name",
            value=((final_party.get("short_name") if final_party else "") or ""),
            disabled=party_disabled,
            key=f"party_short_{default_party_key}_{default_po_key}",
        )
        company_address = st.text_area(
            "Address",
            value=(final_party["address"] if final_party else ""),
            help="Use | where you want a line break in Delivery Challan.",
            height=72,
            disabled=party_disabled,
            key=f"address_{default_party_key}_{default_po_key}",
        )
        c3, c4, c5, c6 = st.columns(4)
        company_gstin = c3.text_input(
            "GSTIN",
            value=(final_party["gstin"] if final_party else ""),
            disabled=party_disabled,
            key=f"gstin_{default_party_key}_{default_po_key}",
        )
        company_place = c4.text_input(
            "Place",
            value=(final_party["place"] if final_party else ""),
            disabled=party_disabled,
            key=f"place_{default_party_key}_{default_po_key}",
        )
        company_state = c5.text_input(
            "State",
            value=(final_party["state"] if final_party else "GUJARAT"),
            disabled=party_disabled,
            key=f"state_{default_party_key}_{default_po_key}",
        )
        company_state_code = c6.text_input(
            "State Code",
            value=(final_party["state_code"] if final_party else "24"),
            disabled=party_disabled,
            key=f"state_code_{default_party_key}_{default_po_key}",
        )

        st.markdown("### 5. Transporter and Customer PO")
        c1, c2 = st.columns([1, 1])
        transporter_choice = c1.selectbox(
            "Existing Transporter", [""] + transporters
        )
        normalized_vehicle_for_lookup = (
            _safe_normalize_vehicle(vehicle_no_input)
            if vehicle_no_input.strip() else None
        )
        inferred_transporter = (
            db.transporter_for_vehicle(normalized_vehicle_for_lookup)
            if normalized_vehicle_for_lookup else None
        )
        transporter_default = (
            transporter_choice or inferred_transporter or "SHREE KARNI"
        )
        transporter = c2.text_input(
            "Transporter Name", value=transporter_default,
            help=(
                "Prefer selecting from master data. If this vehicle was used "
                "before, transporter is auto-filled from its last transaction."
            ),
        )

        c3, c4 = st.columns([1.4, 1])
        if selected_po:
            customer_po_number = c3.text_input(
                "Customer PO Number", value=selected_po["po_number"],
                disabled=True,
            )
            po_default_d = _parse_iso_date_safe(selected_po["po_date"])
            customer_po_date_d = c4.date_input(
                "Customer PO Date", value=po_default_d,
                format="DD/MM/YYYY", disabled=True,
            )
            st.caption(
                "Existing PO selected: PO number/date come from DB; party is "
                "locked for this transaction."
            )
        else:
            customer_po_number = c3.text_input(
                "Customer PO Number", value="",
                help="If this PO exists uniquely, party & PO date auto-derive.",
            )
            customer_po_date_d = c4.date_input(
                "Customer PO Date", value=date.today(), format="DD/MM/YYYY"
            )
            st.caption(
                "New PO will be saved against the selected/manual party "
                "after generation."
            )

        st.markdown("### 6. Commercials")
        c1, c2, c3 = st.columns([1, 1, 1])
        rate_per_kg = c1.text_input("Rate / Kg", value="305")
        transport_mode = c2.text_input(
            "Transport Mode", value=DEFAULT_TRANSPORT_MODE
        )
        charges_rs = c3.number_input(
            "Weight Slip Charges Rs", min_value=0, value=0, step=1
        )

        # Live KPIs.
        rate_dec = _maybe_decimal(rate_per_kg)
        gst_dec = _maybe_decimal(gst_percent)
        taxable_preview = "—"
        grand_preview = "—"
        if rate_dec is not None and gst_dec is not None and net_weight_kg > 0:
            taxable = money2(Decimal(net_weight_kg) * rate_dec)
            grand = money2(taxable * (Decimal("100") + gst_dec) / Decimal("100"))
            taxable_preview = f"\u20b9 {taxable:,.2f}"
            grand_preview = f"\u20b9 {grand:,.2f}"
        st.markdown(
            f'<div class="cx-kpis">'
            f'<div class="cx-kpi"><div class="cx-kl">Net weight</div>'
            f'<div class="cx-kv">{max(0, net_weight_kg)} Kg</div></div>'
            f'<div class="cx-kpi"><div class="cx-kl">Taxable (preview)</div>'
            f'<div class="cx-kv">{taxable_preview}</div></div>'
            f'<div class="cx-kpi"><div class="cx-kl">Grand total (preview)</div>'
            f'<div class="cx-kv">{grand_preview}</div></div>'
            f'</div>',
            unsafe_allow_html=True,
        )

        submitting = st.session_state.get("submitting", False)
        submitted = st.form_submit_button(
            "Generating…" if submitting else "Generate dispatch packet",
            type="primary",
            use_container_width=True,
            disabled=submitting,
        )

    if submitted and not st.session_state.get("submitting", False):
        st.session_state["submitting"] = True
        try:
            normalized_vehicle = normalize_vehicle_for_weight(vehicle_no_input)
            tare_datetime_text = _to_dt_string(tare_date_d, tare_time_t)
            invoice_date_text = _to_date_string(
                tare_date_d if match_invoice_to_tare else invoice_date_d
            )
            dc_mode = (
                "weight_tare_date"
                if dc_date_mode_label == "Same as weight slip second date"
                else "invoice_date"
            )
            input_data = {
                "selected_party_id":
                    str(final_party["id"]) if final_party else "",
                "selected_po_id":
                    str(selected_po["po_id"]) if selected_po else "",
                "invoice_no": invoice_no,
                "invoice_date": invoice_date_text,
                "invoice_date_mode":
                    "weight_tare_date" if match_invoice_to_tare else "manual",
                "dc_date_mode": dc_mode,
                "vehicle_no": normalized_vehicle,
                "rst_no": rst_no.strip(),
                "gross_weight_kg": int(gross_weight_kg),
                "tare_weight_kg": int(tare_weight_kg),
                "tare_datetime": tare_datetime_text,
                "company_name": company_name,
                "party_short_name": party_short_name,
                "company_address": company_address,
                "company_gstin": company_gstin,
                "company_place": company_place,
                "company_state": company_state,
                "company_state_code": company_state_code,
                "rate_per_kg": rate_per_kg,
                "gst_percent": gst_percent,
                "transporter": transporter,
                "transport_mode": transport_mode,
                "customer_po_number": customer_po_number,
                "customer_po_date": _to_date_string(customer_po_date_d),
                "charges_rs": int(charges_rs),
                "eway_bill_file": eway_bill_file,
                "scan_packet":    bool(scan_packet),
                "scan_dpi":       int(scan_dpi),
            }
            with st.spinner(
                "Stamping Weight Slip · Delivery Challan · Invoice · COA · "
                "merging dispatch packet…"
            ):
                result = generate_transaction(input_data, actor=current_username)
            st.session_state["last_result"] = result
        except Exception as exc:  # noqa: BLE001
            error_id = new_error_reference()
            log.exception(
                "form transaction generation failed error_id=%s actor=%s",
                error_id, current_username,
            )
            render_error(exc, error_id)
        finally:
            st.session_state["submitting"] = False

    # Show last result if present.
    result = st.session_state.get("last_result")
    if result and not st.session_state.get("submitting", False):
        v = result["values"]
        outputs = result["outputs"]
        # HTML-escape every dynamic value (even validated input — defense in depth).
        tx_id   = html.escape(str(result['transaction_id']))
        inv_no  = html.escape(str(v['invoice_no']))
        chln_no = html.escape(str(v['challan_no']))
        rst_no  = html.escape(str(v['rst_no']))
        st.markdown(
            f"""<div class="cx-ok">
                <div class="cx-ok-ic">
                    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor"
                         stroke-width="3" stroke-linecap="round" stroke-linejoin="round"
                         width="24" height="24">
                        <polyline points="20 6 9 17 4 12"></polyline>
                    </svg>
                </div>
                <div class="cx-ok-b">
                    <div class="cx-ok-t">Dispatch packet generated</div>
                    <div class="cx-ok-m">
                        Transaction <b>#{tx_id}</b> &nbsp;·&nbsp;
                        Invoice <b>{inv_no}</b> &nbsp;·&nbsp;
                        Challan <b>{chln_no}</b> &nbsp;·&nbsp;
                        RST <b>{rst_no}</b>
                    </div>
                </div>
            </div>""",
            unsafe_allow_html=True,
        )
        st.json(
            {
                "invoice_no": v["invoice_no"],
                "challan_no": v["challan_no"],
                "rst_no": v["rst_no"],
                "party": v["party_name"],
                "po_number": v.get("customer_po_number"),
                "po_date": v.get("po_date"),
                "net_weight_kg": v["net_weight_kg"],
                "gross_time": v["gross_datetime"],
                "tare_time": v["tare_datetime"],
                "coa_mfg_date": v["mfg_date"],
                "coa_batch_no": v["batch_no"],
                "eway_bill_file": outputs.get("eway_bill"),
            },
            expanded=False,
        )

        st.markdown("#### Preview")
        preview_specs = [
            ("Weight Slip", outputs.get("wt")),
            ("Delivery Challan", outputs.get("dc")),
            ("Invoice", outputs.get("invoice")),
            ("COA", outputs.get("coa")),
        ]
        thumbs_html = ['<div class="cx-thumbs">']
        for label, path in preview_specs:
            b64 = _pdf_thumbnail_b64(path) if path else None
            if b64:
                thumbs_html.append(
                    f'<div class="cx-thumb">'
                    f'<img src="data:image/png;base64,{b64}" alt="{label}"/>'
                    f'<div class="cx-thumb-n">{label}</div></div>'
                )
        thumbs_html.append("</div>")
        st.markdown("\n".join(thumbs_html), unsafe_allow_html=True)

        st.markdown("#### Download")
        d1, d2, d3, d4, d5 = st.columns(5)
        with d1:
            _open_pdf_button("Weight Slip", outputs.get("wt", ""))
        with d2:
            _open_pdf_button("Delivery Challan", outputs.get("dc", ""))
        with d3:
            _open_pdf_button("Invoice", outputs.get("invoice", ""))
        with d4:
            _open_pdf_button("COA", outputs.get("coa", ""))
        with d5:
            _download_file_button("E-way Bill", outputs.get("eway_bill", "") or "")
        _open_pdf_button("Dispatch Packet (combined)", outputs.get("package", ""))
        if outputs.get("package_scanned"):
            _open_pdf_button(
                "Dispatch Packet (SCANNED look)",
                outputs.get("package_scanned", ""),
            )

        # Email composer (recipients picker + send)
        _render_email_composer(result, current_username)


# -- Master data -------------------------------------------------------------

with tab_masters:
    st.subheader("Master data entry")
    st.write("These entries become dropdowns in the Generate Documents form.")

    m1, m2 = st.columns(2)
    with m1:
        with st.form("party_master_form"):
            st.markdown("#### Add / Update Party")
            p_name = st.text_input("Company Name", value="", key="master_company_name")
            p_short = st.text_input(
                "Weight Slip Short Name", value="", key="master_short_name"
            )
            p_addr = st.text_area(
                "Address", value="", help="Use | for line break.", height=80
            )
            p_gstin = st.text_input("GSTIN", value="")
            pc1, pc2, pc3 = st.columns(3)
            p_place = pc1.text_input("Place", value="")
            p_state = pc2.text_input("State", value="GUJARAT")
            p_code = pc3.text_input("State Code", value="24")
            save_party = st.form_submit_button(
                "Save / Update Party", use_container_width=True
            )
        if save_party:
            try:
                party_id = db.upsert_party({
                    "company_name": p_name, "short_name": p_short,
                    "address": p_addr, "gstin": p_gstin,
                    "place": p_place, "state": p_state, "state_code": p_code,
                })
                st.success(f"Party saved. ID: {party_id}")
                st.rerun()
            except Exception as exc:  # noqa: BLE001
                st.error(str(exc))

    with m2:
        with st.form("transport_vehicle_form"):
            st.markdown("#### Add Transporter / Vehicle")
            new_transporter = st.text_input("Transporter Name", value="")
            new_vehicle = st.text_input(
                "Vehicle No", value="",
                help="Example GJ-12-BZ-6369 or GJ12BZ6369",
            )
            save_tv = st.form_submit_button(
                "Save Transporter / Vehicle", use_container_width=True
            )
        if save_tv:
            try:
                if new_transporter.strip():
                    db.upsert_transporter(new_transporter)
                if new_vehicle.strip():
                    db.upsert_vehicle(normalize_vehicle_for_weight(new_vehicle))
                st.success("Saved.")
                st.rerun()
            except Exception as exc:  # noqa: BLE001
                st.error(str(exc))

    with st.form("po_master_form"):
        st.markdown("#### Add / Update Customer PO")
        latest_vals = db.dropdown_values()
        party_labels2 = [_party_label(p) for p in latest_vals["parties"]]
        party_for_po_label = st.selectbox("Party", party_labels2)
        po_number_new = st.text_input("PO Number", value="")
        po_date_new = st.date_input("PO Date", value=date.today(), format="DD/MM/YYYY")
        save_po = st.form_submit_button("Save PO", use_container_width=True)
    if save_po:
        try:
            if not party_for_po_label:
                raise ValueError("Create party first, then add PO.")
            selected_p = latest_vals["parties"][party_labels2.index(party_for_po_label)]
            po_id = db.upsert_po(
                int(selected_p["id"]), po_number_new,
                po_date_new.strftime("%Y-%m-%d"),
            )
            st.success(f"PO saved. ID: {po_id}")
            st.rerun()
        except Exception as exc:  # noqa: BLE001
            st.error(str(exc))

    # ── Contacts (email recipients) ─────────────────────────────────────────
    st.divider()
    st.markdown("### \U0001F4E7 Email contacts")
    st.caption(
        "These are the people who can be selected when emailing a dispatch "
        "packet from the Generate tab."
    )

    contacts_all = db.list_contacts(active_only=False)
    with st.expander(f"Show all contacts ({len(contacts_all)})", expanded=False):
        if contacts_all:
            df_contacts = pd.DataFrame([
                {
                    "Name":    c["name"],
                    "Email":   c["email"],
                    "Company": c.get("company") or "",
                    "Role":    c.get("role") or "",
                    "Active":  "\u2705" if c["is_active"] else "\u23F8",
                    "ID":      c["id"],
                }
                for c in contacts_all
            ])
            st.dataframe(df_contacts, use_container_width=True, hide_index=True)
        else:
            st.info("No contacts yet. Add one using the form below.")

    with st.form("add_contact_form"):
        cc1, cc2, cc3 = st.columns([1.2, 1.5, 1])
        c_name    = cc1.text_input("Name", placeholder="Ravi Patel")
        c_email   = cc2.text_input("Email", placeholder="ravi@example.com")
        c_company = cc3.text_input("Company", placeholder="(optional)")
        cc4, cc5 = st.columns([1, 3])
        c_role  = cc4.text_input("Role", placeholder="Owner / Accounts / …")
        c_notes = cc5.text_input("Notes", placeholder="(optional)")
        save_contact = st.form_submit_button(
            "Save contact", type="primary", use_container_width=True
        )
    if save_contact:
        if not c_name.strip():
            st.error("Name is required.")
        elif not is_valid_email(c_email):
            st.error(f"Invalid email: {c_email!r}")
        else:
            try:
                cid = db.upsert_contact(
                    name=c_name.strip(), email=c_email.strip(),
                    company=c_company.strip(), role=c_role.strip(),
                    notes=c_notes.strip(), is_active=True,
                )
                st.success(f"Contact saved (ID {cid}). It will appear in the email picker.")
                st.rerun()
            except Exception as exc:  # noqa: BLE001
                st.error(str(exc))

    # Toggle active / delete actions for existing contacts
    if contacts_all:
        with st.expander("Edit a contact (disable / re-enable / delete)", expanded=False):
            pick_label = st.selectbox(
                "Contact",
                options=[
                    f"#{c['id']} — {c['name']} <{c['email']}>"
                    for c in contacts_all
                ],
                key="contact_edit_pick",
            )
            pick_id = int(pick_label.split(" — ", 1)[0].lstrip("#"))
            pick    = db.get_contact(pick_id)
            ac1, ac2, ac3 = st.columns(3)
            if pick["is_active"]:
                if ac1.button("\u23F8 Disable", use_container_width=True, key="ctc_dis"):
                    db.set_contact_active(pick_id, False)
                    st.success(f"Disabled: {pick['name']}")
                    st.rerun()
            else:
                if ac1.button("\u25B6 Re-enable", use_container_width=True, key="ctc_en"):
                    db.set_contact_active(pick_id, True)
                    st.success(f"Re-enabled: {pick['name']}")
                    st.rerun()
            confirm_del = ac2.checkbox(
                "I understand this is permanent",
                key="ctc_del_confirm",
            )
            if ac3.button(
                "\U0001F5D1 Delete forever",
                disabled=not confirm_del,
                use_container_width=True,
                key="ctc_del",
            ):
                db.delete_contact(pick_id)
                st.success(f"Deleted: {pick['name']}")
                st.rerun()

    # -- Admin-only: manage existing master data (edit / soft-delete / restore)
    if is_admin:
        st.divider()
        st.markdown("### \U0001F6E0\uFE0F Manage existing entries (admin)")
        st.caption(
            "Edit or remove parties, vehicles, transporters, and POs. "
            "Removing an entry is a **soft-delete**: it disappears from the "
            "dropdowns but stays in the database so past transactions are never "
            "broken. You can restore it any time."
        )
        mgmt_tabs = st.tabs(["Parties", "Vehicles", "Transporters", "Purchase Orders"])

        with mgmt_tabs[0]:
            show_inactive = st.checkbox("Show removed (inactive) parties", key="pm_show_inactive")
            parties = db.all_parties(include_inactive=show_inactive)
            if not parties:
                st.info("No parties yet.")
            else:
                labels = {
                    f"{p['company_name']} - {p['gstin']}"
                    + ("  [REMOVED]" if not p.get("is_active", 1) else ""): p
                    for p in parties
                }
                pick_label = st.selectbox("Select a party", list(labels.keys()), key="pm_pick")
                p = labels[pick_label]
                usage = db.count_transactions_for_party(int(p["id"]))
                st.caption(f"Used in **{usage}** transaction(s). Status: "
                           + ("Active" if p.get("is_active", 1) else "Removed"))
                with st.form("pm_edit_form"):
                    c1, c2 = st.columns(2)
                    e_name  = c1.text_input("Company name", value=p["company_name"])
                    e_short = c2.text_input("Short name", value=p.get("short_name") or "")
                    e_addr  = st.text_input("Address", value=p["address"])
                    c3, c4 = st.columns(2)
                    e_gstin = c3.text_input("GSTIN", value=p["gstin"], help="You can correct a wrong GSTIN here.")
                    e_place = c4.text_input("Place", value=p["place"])
                    c5, c6 = st.columns(2)
                    e_state = c5.text_input("State", value=p["state"])
                    e_scode = c6.text_input("State code", value=p["state_code"])
                    if st.form_submit_button("Save changes", type="primary"):
                        try:
                            db.update_party(int(p["id"]), {
                                "company_name": e_name, "short_name": e_short,
                                "address": e_addr, "gstin": e_gstin, "place": e_place,
                                "state": e_state, "state_code": e_scode,
                            })
                            audit("master_party_updated", {"actor": current_username, "party_id": p["id"], "gstin": e_gstin.strip().upper()})
                            st.success("Party updated.")
                            st.rerun()
                        except ValueError as exc:
                            st.error(str(exc))
                if p.get("is_active", 1):
                    confirm = st.checkbox("Confirm remove this party", key="pm_confirm_del")
                    if st.button("\U0001F5D1 Remove (soft-delete)", disabled=not confirm, key="pm_del"):
                        db.set_party_active(int(p["id"]), False)
                        audit("master_party_soft_deleted", {"actor": current_username, "party_id": p["id"], "txn_count": usage})
                        st.success(f"Removed {p['company_name']} (history kept).")
                        st.rerun()
                else:
                    if st.button("\u21A9 Restore this party", key="pm_restore"):
                        db.set_party_active(int(p["id"]), True)
                        audit("master_party_restored", {"actor": current_username, "party_id": p["id"]})
                        st.success("Restored.")
                        st.rerun()

        with mgmt_tabs[1]:
            show_inactive = st.checkbox("Show removed (inactive) vehicles", key="vm_show_inactive")
            vehicles = db.all_vehicles(include_inactive=show_inactive)
            if not vehicles:
                st.info("No vehicles yet.")
            else:
                labels = {
                    v["vehicle_no"] + ("  [REMOVED]" if not v.get("is_active", 1) else ""): v
                    for v in vehicles
                }
                pick_label = st.selectbox("Select a vehicle", list(labels.keys()), key="vm_pick")
                v = labels[pick_label]
                usage = db.count_transactions_for_vehicle(int(v["id"]))
                st.caption(f"Used in **{usage}** transaction(s). Status: "
                           + ("Active" if v.get("is_active", 1) else "Removed"))
                with st.form("vm_edit_form"):
                    e_vno = st.text_input("Vehicle number", value=v["vehicle_no"])
                    if st.form_submit_button("Save changes", type="primary"):
                        try:
                            db.update_vehicle(int(v["id"]), e_vno)
                            audit("master_vehicle_updated", {"actor": current_username, "vehicle_id": v["id"], "vehicle_no": e_vno.strip().upper()})
                            st.success("Vehicle updated.")
                            st.rerun()
                        except ValueError as exc:
                            st.error(str(exc))
                if v.get("is_active", 1):
                    confirm = st.checkbox("Confirm remove this vehicle", key="vm_confirm_del")
                    if st.button("\U0001F5D1 Remove (soft-delete)", disabled=not confirm, key="vm_del"):
                        db.set_vehicle_active(int(v["id"]), False)
                        audit("master_vehicle_soft_deleted", {"actor": current_username, "vehicle_id": v["id"], "txn_count": usage})
                        st.success(f"Removed {v['vehicle_no']} (history kept).")
                        st.rerun()
                else:
                    if st.button("\u21A9 Restore this vehicle", key="vm_restore"):
                        db.set_vehicle_active(int(v["id"]), True)
                        audit("master_vehicle_restored", {"actor": current_username, "vehicle_id": v["id"]})
                        st.success("Restored.")
                        st.rerun()

        with mgmt_tabs[2]:
            show_inactive = st.checkbox("Show removed (inactive) transporters", key="tm_show_inactive")
            transporters = db.all_transporters(include_inactive=show_inactive)
            if not transporters:
                st.info("No transporters yet.")
            else:
                labels = {
                    t["name"] + ("  [REMOVED]" if not t.get("is_active", 1) else ""): t
                    for t in transporters
                }
                pick_label = st.selectbox("Select a transporter", list(labels.keys()), key="tm_pick")
                t = labels[pick_label]
                usage = db.count_transactions_for_transporter(int(t["id"]))
                st.caption(f"Used in **{usage}** transaction(s). Status: "
                           + ("Active" if t.get("is_active", 1) else "Removed"))
                with st.form("tm_edit_form"):
                    e_tname = st.text_input("Transporter name", value=t["name"])
                    if st.form_submit_button("Save changes", type="primary"):
                        try:
                            db.update_transporter(int(t["id"]), e_tname)
                            audit("master_transporter_updated", {"actor": current_username, "transporter_id": t["id"], "name": e_tname.strip().upper()})
                            st.success("Transporter updated.")
                            st.rerun()
                        except ValueError as exc:
                            st.error(str(exc))
                if t.get("is_active", 1):
                    confirm = st.checkbox("Confirm remove this transporter", key="tm_confirm_del")
                    if st.button("\U0001F5D1 Remove (soft-delete)", disabled=not confirm, key="tm_del"):
                        db.set_transporter_active(int(t["id"]), False)
                        audit("master_transporter_soft_deleted", {"actor": current_username, "transporter_id": t["id"], "txn_count": usage})
                        st.success(f"Removed {t['name']} (history kept).")
                        st.rerun()
                else:
                    if st.button("\u21A9 Restore this transporter", key="tm_restore"):
                        db.set_transporter_active(int(t["id"]), True)
                        audit("master_transporter_restored", {"actor": current_username, "transporter_id": t["id"]})
                        st.success("Restored.")
                        st.rerun()

        with mgmt_tabs[3]:
            show_inactive = st.checkbox("Show removed (inactive) POs", key="om_show_inactive")
            pos = db.all_purchase_orders(include_inactive=show_inactive)
            if not pos:
                st.info("No purchase orders yet.")
            else:
                labels = {
                    f"{po['po_number']} - {po['company_name']} ({po['po_date']})"
                    + ("  [REMOVED]" if not po.get("is_active", 1) else ""): po
                    for po in pos
                }
                pick_label = st.selectbox("Select a PO", list(labels.keys()), key="om_pick")
                po = labels[pick_label]
                usage = db.count_transactions_for_po(int(po["id"]))
                st.caption(f"Used in **{usage}** transaction(s). Status: "
                           + ("Active" if po.get("is_active", 1) else "Removed"))
                with st.form("om_edit_form"):
                    e_pon = st.text_input("PO number", value=po["po_number"])
                    e_pod = st.text_input("PO date (YYYY-MM-DD)", value=po["po_date"], help="ISO format, e.g. 2026-01-06")
                    if st.form_submit_button("Save changes", type="primary"):
                        try:
                            db.update_po(int(po["id"]), e_pon, e_pod.strip())
                            audit("master_po_updated", {"actor": current_username, "po_id": po["id"], "po_number": e_pon.strip().upper()})
                            st.success("PO updated.")
                            st.rerun()
                        except ValueError as exc:
                            st.error(str(exc))
                if po.get("is_active", 1):
                    confirm = st.checkbox("Confirm remove this PO", key="om_confirm_del")
                    if st.button("\U0001F5D1 Remove (soft-delete)", disabled=not confirm, key="om_del"):
                        db.set_po_active(int(po["id"]), False)
                        audit("master_po_soft_deleted", {"actor": current_username, "po_id": po["id"], "txn_count": usage})
                        st.success(f"Removed PO {po['po_number']} (history kept).")
                        st.rerun()
                else:
                    if st.button("\u21A9 Restore this PO", key="om_restore"):
                        db.set_po_active(int(po["id"]), True)
                        audit("master_po_restored", {"actor": current_username, "po_id": po["id"]})
                        st.success("Restored.")
                        st.rerun()


# -- Saved data --------------------------------------------------------------

with tab_data:
    st.subheader("Saved data")
    st.write("Use this to verify dropdown data and the generated transaction history.")
    data_tab_names = [
        "Transactions", "Parties", "POs", "Recent PO Lookup",
        "Vehicles", "Transporters",
    ]
    data_tabs = st.tabs(data_tab_names)

    with data_tabs[0]:
        rows = db.transaction_history(limit=300)
        st.dataframe(_safe_df(rows), use_container_width=True, hide_index=True)
        _download_table("Download Transactions CSV", rows, "transactions.csv")
        if rows:
            st.markdown("#### Latest transaction files")
            latest = rows[0]
            d1, d2, d3, d4, d5 = st.columns(5)
            with d1:
                _open_pdf_button("Weight Slip", latest.get("output_wt_pdf") or "")
            with d2:
                _open_pdf_button("Delivery Challan", latest.get("output_dc_pdf") or "")
            with d3:
                _open_pdf_button("Invoice", latest.get("output_invoice_pdf") or "")
            with d4:
                _open_pdf_button("COA", latest.get("output_coa_pdf") or "")
            with d5:
                _download_file_button(
                    "E-way Bill", latest.get("output_eway_bill_file") or ""
                )

    with data_tabs[1]:
        rows = db.all_parties()
        st.dataframe(_safe_df(rows), use_container_width=True, hide_index=True)
        _download_table("Download Parties CSV", rows, "parties.csv")

    with data_tabs[2]:
        rows = db.all_purchase_orders()
        st.dataframe(_safe_df(rows), use_container_width=True, hide_index=True)
        _download_table("Download POs CSV", rows, "purchase_orders.csv")

    with data_tabs[3]:
        rows = db.purchase_orders_for_form(days=90, include_older=False)
        st.caption("Same last-90-days PO dataset the form uses.")
        st.dataframe(_safe_df(rows), use_container_width=True, hide_index=True)
        _download_table(
            "Download Recent POs CSV", rows, "recent_purchase_orders_90_days.csv"
        )

    with data_tabs[4]:
        rows = db.all_vehicles()
        st.dataframe(_safe_df(rows), use_container_width=True, hide_index=True)
        _download_table("Download Vehicles CSV", rows, "vehicles.csv")

    with data_tabs[5]:
        rows = db.all_transporters()
        st.dataframe(_safe_df(rows), use_container_width=True, hide_index=True)
        _download_table("Download Transporters CSV", rows, "transporters.csv")


# -- Form rules / help -------------------------------------------------------

with tab_help:
    st.subheader("Locked form / database rules")
    st.markdown(
        """
### Party and PO selection
- PO lookup reads from SQLite master data.
- By default the PO dropdown shows only POs from the last 90 days.
- If a party is selected first, the PO dropdown shows only that party's POs.
- If a PO is selected first, the party is derived and party fields lock.
- A typed PO number that exists uniquely in DB auto-derives party + PO date.
- The same PO number across multiple parties forces explicit selection.

### Weight Slip
- RST No can be blank → auto-generated from the last saved RST + date.
- Vehicle format is `AA-01-BB-1234` or `AA-01-B-1234`; compact like
  `GJ12BZ6369` is normalised.
- Net weight is always `Gross - Tare`.
- You enter only the second/tare date-time; gross/first time is generated
  randomly 3–4 hours earlier.

### Delivery Challan
- Date is either same as invoice date or same as weight-slip second/tare date.
- Time is always same as weight-slip second/tare time.
- Challan number = FY prefix + last 4 digits of invoice serial.
- Quantity and total quantity are always net weight.
- Unit is always `Kg`.

### Invoice
- Invoice number must start with `GT/`.
- Invoice date can be manual or matched to weight-slip second/tare date.
- Vehicle number is copied from weight slip but without dashes.

### COA
- COA date is invoice date in ordinal format.
- MFG date is random 12–15 hours before dispatch/tare time.
- Batch No is the reverse of MFG date: `YYYY/MM/DD`.
- Chlorine, NVM, Moisture and Iron are randomised within approved ranges.
"""
    )


# -- Admin: Users ------------------------------------------------------------

if is_admin and tab_users is not None:
    with tab_users:
        st.subheader("User management")
        st.caption(
            "Create operators, reset passwords, lock/unlock accounts. "
            "Admins can also use the CLI: `python setup_auth_user.py …`."
        )

        with st.form("create_user_form"):
            st.markdown("#### Create or replace a user")
            c1, c2, c3 = st.columns([1, 1, 1])
            new_username = c1.text_input("Username", value="")
            new_full_name = c2.text_input("Full name", value="")
            new_role = c3.selectbox("Role", ["operator", "admin", "viewer"])
            c4, c5 = st.columns([2, 1])
            generated_pw = auth.make_temp_password(14)
            new_password = c4.text_input(
                "Temporary password",
                value=generated_pw,
                help="The user will be forced to change this on first login.",
            )
            force_change = c5.checkbox("Force change on first login", value=True)
            create_clicked = st.form_submit_button(
                "Create / replace user", type="primary", use_container_width=True,
            )
        if create_clicked:
            try:
                user = auth.create_user(
                    username=new_username,
                    password=new_password,
                    full_name=new_full_name,
                    role=new_role,
                    must_change_password=force_change,
                )
                st.success(
                    f"User {user['username']} created. Give the temporary "
                    f"password to the user and have them set up their "
                    f"authenticator with the QR shown below."
                )
                st.code(f"otpauth URI:\n{user['provisioning_uri']}",
                        language="text")
                # Render the QR inline.
                import qrcode
                img = qrcode.make(user['provisioning_uri'])
                buf = io.BytesIO()
                img.save(buf, format="PNG")
                st.image(buf.getvalue(), width=220,
                         caption="Scan in Authy / Google / Microsoft Authenticator")
            except Exception as exc:  # noqa: BLE001
                st.error(str(exc))

        st.markdown("#### Existing users")
        users_list = db.list_auth_users()
        st.dataframe(_safe_df(users_list), use_container_width=True, hide_index=True)

        # Per-user actions.
        if users_list:
            st.markdown("#### Per-user actions")
            usernames = [u["username"] for u in users_list]
            user_choice = st.selectbox("Select user", usernames)
            selected_row = next(
                (u for u in users_list if u["username"] == user_choice), None
            )
            if selected_row:
                ca, cb, cc, cd = st.columns(4)
                with ca:
                    if st.button("Unlock", use_container_width=True):
                        auth.unlock_user(
                            int(selected_row["id"]), actor=current_username
                        )
                        st.success(f"Unlocked {user_choice}.")
                        st.rerun()
                with cb:
                    if int(selected_row["is_active"]):
                        if st.button("Disable", use_container_width=True):
                            auth.set_user_active(
                                int(selected_row["id"]), False,
                                actor=current_username,
                            )
                            st.success(f"Disabled {user_choice}.")
                            st.rerun()
                    else:
                        if st.button("Enable", use_container_width=True):
                            auth.set_user_active(
                                int(selected_row["id"]), True,
                                actor=current_username,
                            )
                            st.success(f"Enabled {user_choice}.")
                            st.rerun()
                with cc:
                    if st.button("Reset password", use_container_width=True):
                        tmp = auth.make_temp_password(14)
                        auth.admin_reset_password(
                            int(selected_row["id"]), tmp,
                            actor=current_username,
                        )
                        st.warning(
                            f"Temporary password set for {user_choice}:"
                        )
                        st.code(tmp)
                        st.info(
                            "Give this password to the user; they will be "
                            "forced to change it on next sign-in."
                        )
                with cd:
                    st.metric(
                        "Failed attempts",
                        int(selected_row.get("failed_attempts") or 0),
                    )

        # ── Folders settings (e-way bill source) ───────────────────────────
        st.divider()
        st.markdown("### \U0001F4C1 Folders settings")
        _cur_eway = db.get_eway_folder()
        _default_eway = str(default_eway_folder())
        st.caption(
            "Where the app looks for e-way bill PDFs (the EWAYBILL folder MIR "
            "writes to). The default follows the current financial year "
            "automatically. Change it here if your path differs."
        )
        with st.form("eway_folder_form"):
            eway_folder_in = st.text_input(
                "E-way bill folder (full Windows path)",
                value=_cur_eway,
                help=(
                    r"e.g. D:\MirReport\2026-2027\2 - CHEMX SPECIALITY "
                    r"CHEMICALS\EWAYBILL"
                ),
            )
            fcol1, fcol2 = st.columns(2)
            save_eway = fcol1.form_submit_button(
                "Save folder", type="primary", use_container_width=True
            )
            reset_eway = fcol2.form_submit_button(
                "Reset to FY default", use_container_width=True
            )
            if save_eway:
                new_path = eway_folder_in.strip()
                if not new_path:
                    st.error("Folder path cannot be empty.")
                else:
                    db.set_eway_folder(new_path, actor=current_username)
                    exists = Path(new_path).is_dir()
                    audit("eway_folder_updated",
                          {"actor": current_username, "path": new_path,
                           "exists_on_disk": exists})
                    if exists:
                        st.success(f"Saved. Folder exists: {new_path}")
                    else:
                        st.warning(
                            f"Saved, but this folder does NOT exist yet on the "
                            f"server: {new_path}. E-way bills won't appear until "
                            f"the folder exists."
                        )
                    st.rerun()
            if reset_eway:
                db.set_eway_folder(_default_eway, actor=current_username)
                audit("eway_folder_reset",
                      {"actor": current_username, "path": _default_eway})
                st.success(f"Reset to financial-year default: {_default_eway}")
                st.rerun()
        if Path(_cur_eway).is_dir():
            st.caption(f"\u2705 Current folder exists on disk: `{_cur_eway}`")
        else:
            st.caption(f"\u26A0\uFE0F Current folder not found on disk: `{_cur_eway}`")

        # ── Email (SMTP) settings ──────────────────────────────────────────
        st.divider()
        st.markdown("### \U0001F4E7 Email (SMTP) settings")
        st.caption(
            "These credentials are encrypted at rest using AES-256-GCM with "
            "the same master key that protects TOTP secrets. They are "
            "decrypted only when actually sending an email."
        )

        smtp_cfg = _load_smtp_config()
        cfg_configured = _smtp_is_configured(smtp_cfg)
        st.write(
            "**Status:** "
            + ("\u2705 Configured" if cfg_configured else "\u26A0\ufe0f Not configured")
        )

        # ── Provider preset selector (OUTSIDE the form so it reruns on change) ──
        # Picking a preset pre-fills host/port/mode. You still type user+password.
        # "Custom / keep saved" leaves the saved values untouched.
        _SMTP_PRESETS = {
            "Custom / keep saved":  None,
            "Zoho Mail (India)":    {"host": "smtp.zoho.in",       "port": 587, "mode": "starttls"},
            "Zoho Mail (global)":   {"host": "smtp.zoho.com",      "port": 587, "mode": "starttls"},
            "Zoho ZeptoMail (India)":  {"host": "smtp.zeptomail.in",  "port": 587, "mode": "starttls"},
            "Zoho ZeptoMail (global)": {"host": "smtp.zeptomail.com", "port": 587, "mode": "starttls"},
            "Brevo":                {"host": "smtp-relay.brevo.com",  "port": 587, "mode": "starttls"},
            "SendGrid":             {"host": "smtp.sendgrid.net",     "port": 587, "mode": "starttls"},
            "Amazon SES (Mumbai)":  {"host": "email-smtp.ap-south-1.amazonaws.com", "port": 587, "mode": "starttls"},
            "Mailgun":              {"host": "smtp.mailgun.org",      "port": 587, "mode": "starttls"},
            "Gmail / Google Workspace": {"host": "smtp.gmail.com",    "port": 587, "mode": "starttls"},
            "Outlook / Microsoft 365":  {"host": "smtp.office365.com","port": 587, "mode": "starttls"},
        }
        preset_name = st.selectbox(
            "Provider preset (optional)",
            options=list(_SMTP_PRESETS.keys()),
            index=0,
            help=(
                "Pick your email provider to auto-fill host/port. You only need to "
                "enter the username and password. The send button works with ANY "
                "of these -- no code change, just credentials."
            ),
            key="smtp_preset_pick",
        )
        _preset = _SMTP_PRESETS[preset_name]
        if _preset:
            st.caption(
                f"Preset: host **{_preset['host']}**, port **{_preset['port']}**, "
                f"mode **{_preset['mode']}**. "
                + (
                    "SendGrid: username is the literal word `apikey`, password is your API key."
                    if preset_name == "SendGrid"
                    else "ZeptoMail: in the SMTP username field type the literal word "
                         "`emailapikey`, and in the password field paste the Mail Agent's "
                         "send-mail TOKEN (not your Zoho password). Verify your domain in "
                         "ZeptoMail first so the From address is allowed."
                    if "ZeptoMail" in preset_name
                    else "Use your mailbox address as the username, App Password if 2FA is on."
                )
            )

        # Defaults: a chosen preset wins; otherwise fall back to saved config.
        _def_host = _preset["host"] if _preset else (smtp_cfg["host"] or "smtp.zoho.in")
        _def_port = _preset["port"] if _preset else (int(smtp_cfg["port"]) if smtp_cfg["port"] else 587)
        _def_mode = _preset["mode"] if _preset else (smtp_cfg["mode"] or "starttls")

        with st.form("smtp_config_form"):
            sc1, sc2, sc3 = st.columns([2, 1, 1])
            smtp_host = sc1.text_input(
                "SMTP host",
                value=_def_host,
                placeholder="smtp.zoho.in",
                help=(
                    "Auto-filled by the preset above. "
                    "Zoho India: smtp.zoho.in · ZeptoMail: smtp.zeptomail.in · "
                    "SendGrid: smtp.sendgrid.net · Brevo: smtp-relay.brevo.com"
                ),
            )
            smtp_port = sc2.number_input(
                "Port",
                min_value=1, max_value=65535,
                value=_def_port,
                step=1,
                help="587 for STARTTLS (all the presets), 465 for SSL.",
            )
            smtp_mode = sc3.selectbox(
                "Mode",
                options=["starttls", "ssl", "none"],
                index=["starttls", "ssl", "none"].index(_def_mode),
                help="STARTTLS for port 587, SSL for port 465.",
            )

            su1, su2 = st.columns(2)
            smtp_user = su1.text_input(
                "SMTP username",
                value=smtp_cfg["user"] or "info@chemx.co.in",
                placeholder="info@chemx.co.in",
                autocomplete="off",
                help=(
                    "For Zoho, this is your full Zoho Mail address. "
                    "If you have 2FA on Zoho, you'll need an App Password "
                    "from zoho.com → My Account → Security → App Passwords."
                ),
            )
            existing_pw_set = bool(smtp_cfg["password"])
            smtp_password = su2.text_input(
                "SMTP password",
                value="",
                type="password",
                placeholder=(
                    "(unchanged — already saved)" if existing_pw_set
                    else "Zoho password or App Password"
                ),
                autocomplete="new-password",
                help="Leave blank to keep the existing password.",
            )

            sf1, sf2, sf3 = st.columns([1.2, 1.2, 1.5])
            from_addr = sf1.text_input(
                "From address",
                value=smtp_cfg["from_addr"] or "info@chemx.co.in",
                placeholder="info@chemx.co.in",
                help="Must be a valid address on the Zoho account, or aliased to it.",
            )
            from_name = sf2.text_input(
                "From name",
                value=smtp_cfg["from_name"] or "ChemX Speciality Chemicals",
            )
            reply_to = sf3.text_input(
                "Reply-To (optional)",
                value=smtp_cfg["reply_to"],
                placeholder="(defaults to From address)",
            )

            # Permanent Cc list — added to every outgoing email automatically.
            always_cc_input = st.text_input(
                "Always Cc (comma-separated)",
                value=smtp_cfg["always_cc"] or "nayan.p@chemx.co.in",
                placeholder="nayan.p@chemx.co.in, accounts@chemx.co.in",
                help=(
                    "These addresses are added to the Cc of EVERY outgoing "
                    "email — useful for record-keeping, supervisor copy, etc. "
                    "Leave blank to disable."
                ),
            )

            sb1, sb2 = st.columns(2)
            save_clicked = sb1.form_submit_button(
                "Save SMTP settings", type="primary", use_container_width=True,
            )
            test_clicked = sb2.form_submit_button(
                "Test connection (no email sent)", use_container_width=True,
            )

        if save_clicked:
            errs = []
            if not smtp_host.strip():
                errs.append("SMTP host is required")
            if not from_addr.strip() or not is_valid_email(from_addr.strip()):
                errs.append(f"Invalid From address: {from_addr!r}")
            if reply_to.strip() and not is_valid_email(reply_to.strip()):
                errs.append(f"Invalid Reply-To: {reply_to!r}")
            # Validate every always-CC address
            cc_list_to_save = [
                a.strip() for a in (always_cc_input or "").split(",") if a.strip()
            ]
            bad_cc = [a for a in cc_list_to_save if not is_valid_email(a)]
            if bad_cc:
                errs.append(f"Invalid Always-Cc address(es): {', '.join(bad_cc)}")
            if not existing_pw_set and not smtp_password and smtp_user.strip():
                errs.append("Password is required for the first save.")
            if errs:
                for e in errs:
                    st.error(e)
            else:
                actor = (st.session_state.get("auth_user") or {}).get("username", "")
                db.set_app_config(_SMTP_KEY_HOST,      smtp_host.strip(),     encrypted=False, actor=actor)
                db.set_app_config(_SMTP_KEY_PORT,      str(int(smtp_port)),   encrypted=False, actor=actor)
                db.set_app_config(_SMTP_KEY_USER,      smtp_user.strip(),     encrypted=False, actor=actor)
                db.set_app_config(_SMTP_KEY_MODE,      smtp_mode,             encrypted=False, actor=actor)
                db.set_app_config(_SMTP_KEY_FROM_ADDR, from_addr.strip(),     encrypted=False, actor=actor)
                db.set_app_config(_SMTP_KEY_FROM_NAME, from_name.strip(),     encrypted=False, actor=actor)
                db.set_app_config(_SMTP_KEY_REPLY_TO,  reply_to.strip(),      encrypted=False, actor=actor)
                db.set_app_config(_SMTP_KEY_ALWAYS_CC, ",".join(cc_list_to_save), encrypted=False, actor=actor)
                if smtp_password:
                    db.set_app_config(_SMTP_KEY_PASSWORD, smtp_password, encrypted=True, actor=actor)
                # Audit the config change explicitly — without this, an admin
                # could silently redirect outbound email to a different host.
                # The audit payload deliberately excludes the password itself.
                from transaction_docs.logging_config import audit as _audit
                _audit("smtp_config_updated", {
                    "actor":          actor,
                    "host":           smtp_host.strip(),
                    "port":           int(smtp_port),
                    "mode":           smtp_mode,
                    "user":           smtp_user.strip(),
                    "from_addr":      from_addr.strip(),
                    "from_name":      from_name.strip(),
                    "reply_to":       reply_to.strip(),
                    "always_cc":      cc_list_to_save,
                    "password_changed": bool(smtp_password),
                })
                st.success("SMTP settings saved (password encrypted with master.key).")
                st.rerun()

        if test_clicked:
            try:
                pw = smtp_password or smtp_cfg["password"]
                with st.spinner("Connecting to SMTP server\u2026"):
                    msg = smtp_smoke_test(
                        smtp_host=smtp_host.strip(),
                        smtp_port=int(smtp_port),
                        smtp_user=smtp_user.strip(),
                        smtp_password=pw,
                        smtp_mode=smtp_mode,
                    )
                st.success(f"\u2705 {msg}")
            except EmailError as exc:
                st.error(f"Test failed: {exc}")


# -- Admin: Audit log --------------------------------------------------------

if is_admin and tab_audit is not None:
    with tab_audit:
        st.subheader("Audit log")
        st.caption(
            "In-DB mirror of every security-relevant event. The full "
            "JSON-Lines log is at logs/audit.jsonl."
        )
        c1, c2, c3 = st.columns(3)
        filter_event = c1.text_input(
            "Event filter (LIKE)", value="",
            help="Example: login_% to see all login events.",
        ).strip() or None
        filter_actor = c2.text_input("Actor (exact)", value="").strip() or None
        limit = int(c3.number_input(
            "Limit", min_value=10, max_value=2000, value=200, step=10
        ))
        rows = db.query_audit_events(
            limit=limit, event_like=filter_event, actor=filter_actor
        )
        st.dataframe(_safe_df(rows), use_container_width=True, hide_index=True)
        _download_table("Download Audit CSV", rows, "audit_events.csv")
