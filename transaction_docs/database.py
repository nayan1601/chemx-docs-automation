"""SQLite persistence — V9 fresh-deploy schema.

This module assumes a fresh deployment.  There is **no migration code** —
the schema is created in one shot and is internally consistent.  If you need
to extend the schema later, add a clearly-labelled migration block; don't
mutate the canonical CREATE statements (so newcomers can always read the
schema as it is, not as a sequence of edits).

Design points
-------------

* SQLite ``STRICT`` tables (3.37+) — column type affinity is enforced, so
  ``INTEGER`` columns can't silently accept text and vice versa.
* All datetimes are stored as ISO ``YYYY-MM-DD HH:MM:SS`` strings.  This is
  the only place datetimes live in the DB; display formatting belongs in the
  UI/PDF layer.
* ``CHECK`` constraints enforce enums (role, is_active, etc.) at the DB level.
* TOTP secrets are stored as Fernet ciphertexts via :mod:`transaction_docs.crypto`.
* WAL journal mode is set at first connection.
* An ``audit_events`` table mirrors the JSON-Lines audit log so the operator
  can query it via SQL ("show me all login failures in the last 24 h").
"""

from __future__ import annotations

import csv
import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from io import StringIO
from typing import Iterator

from .config import DB_PATH
from .logging_config import get_logger
from .utils import fmt_iso_date, fmt_iso_datetime

log = get_logger(__name__)


# ---------------------------------------------------------------------------
# Schema.
# ---------------------------------------------------------------------------

SCHEMA = """
PRAGMA foreign_keys = ON;

-- =======================================================================
-- Auth.
-- =======================================================================

CREATE TABLE IF NOT EXISTS auth_users (
    id                     INTEGER PRIMARY KEY AUTOINCREMENT,
    username               TEXT    NOT NULL UNIQUE COLLATE NOCASE,
    password_hash          TEXT    NOT NULL,
    password_algo          TEXT    NOT NULL DEFAULT 'bcrypt-2b',
    password_changed_at    TEXT    NOT NULL,
    must_change_password   INTEGER NOT NULL DEFAULT 0
                           CHECK(must_change_password IN (0, 1)),
    full_name              TEXT    NOT NULL,
    email                  TEXT,
    role                   TEXT    NOT NULL
                           CHECK(role IN ('admin', 'operator', 'viewer')),
    totp_secret_encrypted  TEXT    NOT NULL,
    is_active              INTEGER NOT NULL DEFAULT 1
                           CHECK(is_active IN (0, 1)),
    failed_attempts        INTEGER NOT NULL DEFAULT 0,
    locked_until           TEXT,
    last_totp_code         TEXT,
    last_totp_at           TEXT,
    last_login_at          TEXT,
    created_at             TEXT    NOT NULL,
    updated_at             TEXT    NOT NULL
) STRICT;

CREATE INDEX IF NOT EXISTS idx_auth_users_active ON auth_users(is_active);

-- =======================================================================
-- Master data.
-- =======================================================================

CREATE TABLE IF NOT EXISTS parties (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    company_name TEXT    NOT NULL,
    short_name   TEXT,
    address      TEXT    NOT NULL,
    gstin        TEXT    NOT NULL UNIQUE COLLATE NOCASE,
    place        TEXT    NOT NULL,
    state        TEXT    NOT NULL,
    state_code   TEXT    NOT NULL,
    is_active    INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0,1)),
    created_at   TEXT    NOT NULL,
    updated_at   TEXT    NOT NULL
) STRICT;

CREATE INDEX IF NOT EXISTS idx_parties_gstin ON parties(gstin);

CREATE TABLE IF NOT EXISTS vehicles (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    vehicle_no TEXT    NOT NULL UNIQUE COLLATE NOCASE,
    is_active  INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0,1)),
    created_at TEXT    NOT NULL
) STRICT;

CREATE TABLE IF NOT EXISTS transporters (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    name       TEXT    NOT NULL UNIQUE COLLATE NOCASE,
    is_active  INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0,1)),
    created_at TEXT    NOT NULL
) STRICT;

CREATE TABLE IF NOT EXISTS purchase_orders (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    party_id   INTEGER NOT NULL REFERENCES parties(id),
    po_number  TEXT    NOT NULL COLLATE NOCASE,
    po_date    TEXT    NOT NULL,   -- ISO YYYY-MM-DD
    is_active  INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0,1)),
    created_at TEXT    NOT NULL,
    updated_at TEXT    NOT NULL,
    UNIQUE(party_id, po_number)
) STRICT;

CREATE INDEX IF NOT EXISTS idx_purchase_orders_po_num
    ON purchase_orders(po_number);
CREATE INDEX IF NOT EXISTS idx_purchase_orders_party
    ON purchase_orders(party_id);
CREATE INDEX IF NOT EXISTS idx_purchase_orders_po_date
    ON purchase_orders(po_date);

-- =======================================================================
-- Transactions.  Every datetime is ISO 8601.
-- =======================================================================

CREATE TABLE IF NOT EXISTS transactions (
    id                       INTEGER PRIMARY KEY AUTOINCREMENT,
    invoice_no               TEXT    NOT NULL UNIQUE COLLATE NOCASE,
    invoice_date             TEXT    NOT NULL,   -- ISO YYYY-MM-DD
    challan_no               TEXT    NOT NULL,
    rst_no                   INTEGER NOT NULL,
    party_id                 INTEGER NOT NULL REFERENCES parties(id),
    vehicle_id               INTEGER NOT NULL REFERENCES vehicles(id),
    transporter_id           INTEGER NOT NULL REFERENCES transporters(id),
    po_id                    INTEGER REFERENCES purchase_orders(id),
    gross_weight_kg          INTEGER NOT NULL CHECK(gross_weight_kg > 0),
    tare_weight_kg           INTEGER NOT NULL CHECK(tare_weight_kg > 0),
    net_weight_kg            INTEGER NOT NULL CHECK(net_weight_kg > 0),
    gross_datetime           TEXT    NOT NULL,   -- ISO YYYY-MM-DD HH:MM:SS
    tare_datetime            TEXT    NOT NULL,   -- ISO YYYY-MM-DD HH:MM:SS
    dc_date                  TEXT    NOT NULL,   -- ISO YYYY-MM-DD
    dc_time                  TEXT    NOT NULL,   -- HH:MM
    rate_per_kg              TEXT    NOT NULL,
    gst_percent              TEXT    NOT NULL,
    taxable_value            TEXT    NOT NULL,
    cgst_amount              TEXT    NOT NULL,
    sgst_amount              TEXT    NOT NULL,
    igst_amount              TEXT    NOT NULL,
    grand_total              TEXT    NOT NULL,
    output_checklist_pdf     TEXT,
    output_wt_pdf            TEXT,
    output_dc_pdf            TEXT,
    output_invoice_pdf       TEXT,
    output_coa_pdf           TEXT,
    output_packet_pdf        TEXT,
    output_eway_bill_file    TEXT,
    coa_mfg_date             TEXT,   -- ISO YYYY-MM-DD
    coa_batch_no             TEXT,
    coa_chlorine_result      TEXT,
    coa_nvm_result           TEXT,
    coa_moisture_result      TEXT,
    coa_iron_result          TEXT,
    created_by               TEXT,
    created_at               TEXT    NOT NULL
) STRICT;

CREATE INDEX IF NOT EXISTS idx_transactions_invoice
    ON transactions(invoice_no);
CREATE INDEX IF NOT EXISTS idx_transactions_tare
    ON transactions(tare_datetime);
CREATE INDEX IF NOT EXISTS idx_transactions_invoice_date
    ON transactions(invoice_date);
CREATE INDEX IF NOT EXISTS idx_transactions_party
    ON transactions(party_id);
CREATE INDEX IF NOT EXISTS idx_transactions_created_by
    ON transactions(created_by);

-- =======================================================================
-- Audit events — mirror of the JSON-Lines log for SQL queries.
-- =======================================================================

CREATE TABLE IF NOT EXISTS audit_events (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    ts            TEXT    NOT NULL,           -- ISO 8601 UTC
    event         TEXT    NOT NULL,
    actor         TEXT,                       -- username when known
    payload_json  TEXT    NOT NULL            -- JSON blob (no PII passwords)
) STRICT;

CREATE INDEX IF NOT EXISTS idx_audit_events_ts ON audit_events(ts);
CREATE INDEX IF NOT EXISTS idx_audit_events_event ON audit_events(event);
CREATE INDEX IF NOT EXISTS idx_audit_events_actor ON audit_events(actor);

-- Email contacts master (V9.3+).
-- Used by the "Email packet" feature on the Generate tab.
CREATE TABLE IF NOT EXISTS contacts (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    name       TEXT    NOT NULL,
    email      TEXT    NOT NULL  COLLATE NOCASE,
    company    TEXT,
    role       TEXT,
    notes      TEXT,
    is_active  INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1)),
    created_at TEXT    NOT NULL,
    updated_at TEXT    NOT NULL,
    UNIQUE(email)                              -- one row per address
) STRICT;

CREATE INDEX IF NOT EXISTS idx_contacts_active ON contacts(is_active, name);

-- Generic encrypted-at-rest application config (SMTP credentials, etc.).
-- Values are AES-256-GCM-encrypted with secrets/master.key, identical to
-- TOTP secrets, so a DB-only leak does not expose plaintext credentials.
CREATE TABLE IF NOT EXISTS app_config (
    key            TEXT PRIMARY KEY,
    value          TEXT,                       -- plaintext for non-secret keys
    value_encrypted TEXT,                      -- v2:... AES-GCM for secret keys
    updated_at     TEXT NOT NULL,
    updated_by     TEXT                        -- username
) STRICT;
"""


# ---------------------------------------------------------------------------
# Time helpers.
# ---------------------------------------------------------------------------


def _now_utc_iso() -> str:
    """Current UTC instant, ISO-formatted, microseconds trimmed."""
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


# ---------------------------------------------------------------------------
# Connection management.
# ---------------------------------------------------------------------------

_WAL_SET = False


@contextmanager
def connect() -> Iterator[sqlite3.Connection]:
    """Open a transactional SQLite connection (sets WAL on first call)."""
    global _WAL_SET
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=15.0, isolation_level="DEFERRED")
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    if not _WAL_SET:
        try:
            conn.execute("PRAGMA journal_mode = WAL")
            conn.execute("PRAGMA synchronous = NORMAL")
            _WAL_SET = True
        except sqlite3.Error:
            log.warning("could not enable WAL mode; falling back to rollback journal")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        log.exception("database transaction rolled back")
        raise
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# init_db — fresh-deploy only.  No migrations.
# ---------------------------------------------------------------------------


def _migrate_add_is_active(conn) -> None:
    """Idempotently add the is_active column to master tables on EXISTING DBs.

    Fresh installs get is_active from the CREATE TABLE statements above.  But a
    database created before this feature won't have the column (CREATE TABLE IF
    NOT EXISTS is a no-op on an existing table).  This adds it safely.  SQLite
    allows ADD COLUMN with a constant DEFAULT, so existing rows become active.
    """
    for table in ("parties", "vehicles", "transporters", "purchase_orders"):
        cols = {row["name"] for row in conn.execute(f"PRAGMA table_info({table})")}
        if "is_active" not in cols:
            conn.execute(
                f"ALTER TABLE {table} ADD COLUMN is_active INTEGER NOT NULL DEFAULT 1"
            )
            log.info("migration: added is_active to %s", table)


def init_db(seed: bool = False) -> None:
    """Create the schema (idempotent).  Seeds nothing by default.

    The seed argument is preserved for the unit-test fixture; production
    deployments should call ``init_db()`` (or ``init_db(seed=False)``) so the
    database starts truly empty.
    """
    with connect() as conn:
        conn.executescript(SCHEMA)
        _migrate_add_is_active(conn)
        if seed:
            now = _now_utc_iso()
            conn.execute(
                "INSERT OR IGNORE INTO transporters(name, created_at) VALUES(?, ?)",
                ("SHREE KARNI", now),
            )
            conn.execute(
                "INSERT OR IGNORE INTO transporters(name, created_at) VALUES(?, ?)",
                ("SELF", now),
            )
    log.info("database initialized at %s", DB_PATH)


# ===========================================================================
# Master data — parties / vehicles / transporters / purchase orders.
# ===========================================================================


def upsert_party(data: dict) -> int:
    """Insert/update a party by GSTIN.  All text fields upper-cased + trimmed."""
    now = _now_utc_iso()
    normalized = {
        "company_name": data["company_name"].strip().upper(),
        "short_name": (data.get("short_name") or "").strip().upper(),
        "address": data["address"].strip().upper(),
        "gstin": data["gstin"].strip().upper(),
        "place": data["place"].strip().upper(),
        "state": data["state"].strip().upper(),
        "state_code": str(data["state_code"]).strip(),
    }
    with connect() as conn:
        row = conn.execute(
            "SELECT id FROM parties WHERE gstin=?", (normalized["gstin"],)
        ).fetchone()
        if row:
            conn.execute(
                "UPDATE parties SET company_name=?, short_name=?, address=?, "
                "place=?, state=?, state_code=?, updated_at=? WHERE id=?",
                (
                    normalized["company_name"], normalized["short_name"],
                    normalized["address"], normalized["place"],
                    normalized["state"], normalized["state_code"],
                    now, row["id"],
                ),
            )
            return int(row["id"])

        cur = conn.execute(
            "INSERT INTO parties("
            "company_name, short_name, address, gstin, place, state, "
            "state_code, created_at, updated_at) "
            "VALUES(?,?,?,?,?,?,?,?,?)",
            (
                normalized["company_name"], normalized["short_name"],
                normalized["address"], normalized["gstin"],
                normalized["place"], normalized["state"],
                normalized["state_code"], now, now,
            ),
        )
        return int(cur.lastrowid)


def upsert_vehicle(vehicle_no: str) -> int:
    now = _now_utc_iso()
    vehicle_no = vehicle_no.strip().upper()
    with connect() as conn:
        conn.execute(
            "INSERT OR IGNORE INTO vehicles(vehicle_no, created_at) VALUES(?, ?)",
            (vehicle_no, now),
        )
        row = conn.execute(
            "SELECT id FROM vehicles WHERE vehicle_no=?", (vehicle_no,)
        ).fetchone()
        return int(row["id"])


def upsert_transporter(name: str) -> int:
    now = _now_utc_iso()
    name = (name or "").strip().upper()
    if not name:
        raise ValueError("Transporter name cannot be blank")
    with connect() as conn:
        conn.execute(
            "INSERT OR IGNORE INTO transporters(name, created_at) VALUES(?, ?)",
            (name, now),
        )
        row = conn.execute(
            "SELECT id FROM transporters WHERE name=?", (name,)
        ).fetchone()
        return int(row["id"])


def upsert_po(party_id: int, po_number: str, po_date_iso: str) -> int:
    """Insert/update a PO.  ``po_date_iso`` must be ISO ``YYYY-MM-DD``."""
    now = _now_utc_iso()
    po_number = (po_number or "").strip().upper()
    po_date_iso = (po_date_iso or "").strip()
    if not po_number:
        raise ValueError("PO number cannot be blank")
    if not po_date_iso:
        raise ValueError("PO date cannot be blank")
    with connect() as conn:
        row = conn.execute(
            "SELECT id FROM purchase_orders WHERE party_id=? AND po_number=?",
            (party_id, po_number),
        ).fetchone()
        if row:
            conn.execute(
                "UPDATE purchase_orders SET po_date=?, updated_at=? WHERE id=?",
                (po_date_iso, now, row["id"]),
            )
            return int(row["id"])
        cur = conn.execute(
            "INSERT INTO purchase_orders(party_id, po_number, po_date, "
            "created_at, updated_at) VALUES(?,?,?,?,?)",
            (party_id, po_number, po_date_iso, now, now),
        )
        return int(cur.lastrowid)


# ===========================================================================
# Master data queries.
# ===========================================================================


def get_po_date(party_id: int, po_number: str) -> str | None:
    """Return the stored ISO PO date for a (party, po_number) pair."""
    with connect() as conn:
        row = conn.execute(
            "SELECT po_date FROM purchase_orders WHERE party_id=? AND po_number=?",
            (party_id, (po_number or "").strip().upper()),
        ).fetchone()
        return row["po_date"] if row else None


def get_party_by_id(party_id: int) -> dict | None:
    with connect() as conn:
        row = conn.execute(
            "SELECT id, company_name, short_name, address, gstin, place, "
            "state, state_code FROM parties WHERE id=?",
            (int(party_id),),
        ).fetchone()
        return dict(row) if row else None


def get_po_with_party_by_id(po_id: int) -> dict | None:
    with connect() as conn:
        row = conn.execute(
            """SELECT
                   po.id AS po_id, po.po_number, po.po_date, po.party_id,
                   p.company_name, p.short_name, p.address, p.gstin,
                   p.place, p.state, p.state_code,
                   po.created_at, po.updated_at
               FROM purchase_orders po
               JOIN parties p ON p.id = po.party_id
               WHERE po.id=?""",
            (int(po_id),),
        ).fetchone()
        return dict(row) if row else None


def find_pos_by_number(po_number: str) -> list[dict]:
    po_number = (po_number or "").strip().upper()
    if not po_number:
        return []
    with connect() as conn:
        return [
            dict(r)
            for r in conn.execute(
                """SELECT
                       po.id AS po_id, po.po_number, po.po_date, po.party_id,
                       p.company_name, p.short_name, p.address, p.gstin,
                       p.place, p.state, p.state_code,
                       po.created_at, po.updated_at
                   FROM purchase_orders po
                   JOIN parties p ON p.id = po.party_id
                   WHERE po.po_number=?
                   ORDER BY po.po_date DESC, po.id DESC""",
                (po_number,),
            )
        ]


def purchase_orders_for_form(
    days: int = 90,
    party_id: int | None = None,
    include_older: bool = False,
) -> list[dict]:
    """Return PO rows for the form's PO dropdown.

    With ISO ``po_date`` we can do the date filtering in SQL — no Python
    parsing fallback needed.
    """
    cutoff_iso = fmt_iso_date(datetime.today() - timedelta(days=int(days)))
    today_iso = fmt_iso_date(datetime.today())

    base = """
        SELECT
            po.id AS po_id, po.po_number, po.po_date, po.party_id,
            p.company_name, p.short_name, p.address, p.gstin,
            p.place, p.state, p.state_code,
            po.created_at, po.updated_at,
            CAST(julianday(?) - julianday(po.po_date) AS INTEGER) AS po_age_days
        FROM purchase_orders po
        JOIN parties p ON p.id = po.party_id
    """
    where: list[str] = []
    params: list[object] = [today_iso]
    # Hide soft-deleted POs and POs whose party has been soft-deleted
    where.append("po.is_active = 1")
    where.append("p.is_active = 1")
    if party_id:
        where.append("po.party_id = ?")
        params.append(int(party_id))
    if not include_older:
        where.append("po.po_date >= ?")
        params.append(cutoff_iso)
    sql = base + (" WHERE " + " AND ".join(where) if where else "")
    sql += " ORDER BY po.po_date DESC, po.id DESC"
    with connect() as conn:
        rows = [dict(r) for r in conn.execute(sql, params)]
    for row in rows:
        row["is_within_90_days"] = (
            row.get("po_age_days") is not None and row["po_age_days"] <= 90
        )
    return rows


# ===========================================================================
# Auth users.
# ===========================================================================


def create_auth_user(
    username: str,
    password_hash: str,
    full_name: str,
    role: str,
    totp_secret_encrypted: str,
    is_active: bool = True,
    must_change_password: bool = False,
    email: str | None = None,
) -> int:
    """Create or update an auth_users row.

    Counters and lockout are always reset; callers shouldn't worry about
    inheriting a stale locked state when they re-create a user.
    """
    now = _now_utc_iso()
    with connect() as conn:
        row = conn.execute(
            "SELECT id FROM auth_users WHERE username=?", (username,)
        ).fetchone()
        if row:
            conn.execute(
                "UPDATE auth_users SET password_hash=?, password_algo=?, "
                "password_changed_at=?, must_change_password=?, full_name=?, "
                "email=?, role=?, totp_secret_encrypted=?, is_active=?, "
                "failed_attempts=0, locked_until=NULL, last_totp_code=NULL, "
                "last_totp_at=NULL, updated_at=? WHERE id=?",
                (
                    password_hash, "bcrypt-2b", now,
                    1 if must_change_password else 0,
                    full_name, email, role, totp_secret_encrypted,
                    1 if is_active else 0, now, row["id"],
                ),
            )
            return int(row["id"])

        cur = conn.execute(
            "INSERT INTO auth_users("
            "username, password_hash, password_algo, password_changed_at, "
            "must_change_password, full_name, email, role, "
            "totp_secret_encrypted, is_active, created_at, updated_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                username, password_hash, "bcrypt-2b", now,
                1 if must_change_password else 0,
                full_name, email, role, totp_secret_encrypted,
                1 if is_active else 0, now, now,
            ),
        )
        return int(cur.lastrowid)


def get_auth_user_by_username(username: str) -> dict | None:
    username = (username or "").strip()
    if not username:
        return None
    with connect() as conn:
        row = conn.execute(
            "SELECT id, username, password_hash, password_algo, "
            "password_changed_at, must_change_password, full_name, email, "
            "role, totp_secret_encrypted, is_active, failed_attempts, "
            "locked_until, last_totp_code, last_totp_at, last_login_at "
            "FROM auth_users WHERE username=?",
            (username,),
        ).fetchone()
        return dict(row) if row else None


def get_auth_user_by_id(user_id: int) -> dict | None:
    with connect() as conn:
        row = conn.execute(
            "SELECT id, username, full_name, email, role, is_active, "
            "must_change_password, failed_attempts, locked_until, "
            "last_login_at, password_changed_at, created_at, updated_at "
            "FROM auth_users WHERE id=?",
            (int(user_id),),
        ).fetchone()
        return dict(row) if row else None


def auth_user_count() -> int:
    with connect() as conn:
        return int(conn.execute(
            "SELECT COUNT(*) AS c FROM auth_users"
        ).fetchone()["c"])


def record_successful_login(
    user_id: int, last_totp_code: str, last_totp_at: str
) -> None:
    now = _now_utc_iso()
    with connect() as conn:
        conn.execute(
            "UPDATE auth_users SET last_login_at=?, failed_attempts=0, "
            "locked_until=NULL, last_totp_code=?, last_totp_at=?, updated_at=? "
            "WHERE id=?",
            (now, last_totp_code, last_totp_at, now, int(user_id)),
        )


def bump_failed_attempts(
    username: str, new_count: int, locked_until_iso: str | None
) -> None:
    now = _now_utc_iso()
    with connect() as conn:
        conn.execute(
            "UPDATE auth_users SET failed_attempts=?, locked_until=?, "
            "updated_at=? WHERE username=?",
            (int(new_count), locked_until_iso, now, (username or "").strip()),
        )


def set_auth_user_active(user_id: int, active: bool) -> None:
    now = _now_utc_iso()
    with connect() as conn:
        conn.execute(
            "UPDATE auth_users SET is_active=?, updated_at=? WHERE id=?",
            (1 if active else 0, now, int(user_id)),
        )


def change_password(
    user_id: int, new_hash: str, must_change_again: bool = False
) -> None:
    """Update password hash and reset lockout/replay state."""
    now = _now_utc_iso()
    with connect() as conn:
        conn.execute(
            "UPDATE auth_users SET password_hash=?, password_algo=?, "
            "password_changed_at=?, must_change_password=?, failed_attempts=0, "
            "locked_until=NULL, last_totp_code=NULL, last_totp_at=NULL, "
            "updated_at=? WHERE id=?",
            (
                new_hash, "bcrypt-2b", now,
                1 if must_change_again else 0,
                now, int(user_id),
            ),
        )


def admin_reset_user_for_change(user_id: int, new_hash: str) -> None:
    """Admin-initiated password reset that forces the user to change again."""
    change_password(user_id, new_hash, must_change_again=True)


def list_auth_users() -> list[dict]:
    with connect() as conn:
        return [
            dict(r)
            for r in conn.execute(
                "SELECT id, username, full_name, email, role, is_active, "
                "must_change_password, failed_attempts, locked_until, "
                "last_login_at, password_changed_at, created_at, updated_at "
                "FROM auth_users ORDER BY username"
            )
        ]


def unlock_user(user_id: int) -> None:
    """Admin action: drop the lockout immediately."""
    now = _now_utc_iso()
    with connect() as conn:
        conn.execute(
            "UPDATE auth_users SET failed_attempts=0, locked_until=NULL, "
            "updated_at=? WHERE id=?",
            (now, int(user_id)),
        )


# ===========================================================================
# Transactions.
# ===========================================================================


def last_transaction_before_or_on(date_iso: str) -> sqlite3.Row | None:
    """Return the most recent transaction with tare-date ≤ the given ISO date.

    With ISO datetimes natively in the column, this is a clean SQL query
    with no parsing tricks.
    """
    with connect() as conn:
        return conn.execute(
            "SELECT rst_no, tare_datetime FROM transactions "
            "WHERE substr(tare_datetime, 1, 10) <= ? "
            "ORDER BY tare_datetime DESC, id DESC LIMIT 1",
            (date_iso,),
        ).fetchone()


def invoice_exists(invoice_no: str) -> bool:
    with connect() as conn:
        return conn.execute(
            "SELECT 1 FROM transactions WHERE invoice_no=? LIMIT 1",
            (invoice_no.strip().upper(),),
        ).fetchone() is not None


_INSERT_KEYS: tuple[str, ...] = (
    "invoice_no", "invoice_date", "challan_no", "rst_no",
    "party_id", "vehicle_id", "transporter_id", "po_id",
    "gross_weight_kg", "tare_weight_kg", "net_weight_kg",
    "gross_datetime", "tare_datetime", "dc_date", "dc_time",
    "rate_per_kg", "gst_percent",
    "taxable_value", "cgst_amount", "sgst_amount",
    "igst_amount", "grand_total",
    "output_checklist_pdf", "output_wt_pdf", "output_dc_pdf",
    "output_invoice_pdf", "output_coa_pdf", "output_packet_pdf",
    "output_eway_bill_file",
    "coa_mfg_date", "coa_batch_no",
    "coa_chlorine_result", "coa_nvm_result",
    "coa_moisture_result", "coa_iron_result",
    "created_by",
)


def insert_transaction(data: dict) -> int:
    now = _now_utc_iso()
    vals = [data.get(k) for k in _INSERT_KEYS]
    placeholders = ",".join(["?"] * len(_INSERT_KEYS))
    cols = ",".join(_INSERT_KEYS)
    sql = (  # noqa: S608 — column list is hard-coded above, not user input
        f"INSERT INTO transactions({cols}, created_at) "
        f"VALUES({placeholders}, ?)"
    )
    with connect() as conn:
        cur = conn.execute(sql, vals + [now])
        return int(cur.lastrowid)


# ===========================================================================
# Audit events (in-DB mirror of the JSON-Lines log).
# ===========================================================================


def write_audit_event(event: str, actor: str | None, payload: dict) -> None:
    """Write one row to the in-DB audit table."""
    with connect() as conn:
        conn.execute(
            "INSERT INTO audit_events(ts, event, actor, payload_json) "
            "VALUES(?, ?, ?, ?)",
            (
                _now_utc_iso(),
                event,
                actor,
                json.dumps(payload, ensure_ascii=False, default=str),
            ),
        )


def query_audit_events(
    limit: int = 200,
    event_like: str | None = None,
    actor: str | None = None,
    since_iso: str | None = None,
) -> list[dict]:
    """Read the in-DB audit table with optional filters."""
    where: list[str] = []
    params: list[object] = []
    if event_like:
        where.append("event LIKE ?")
        params.append(event_like)
    if actor:
        where.append("actor = ?")
        params.append(actor)
    if since_iso:
        where.append("ts >= ?")
        params.append(since_iso)
    sql = "SELECT id, ts, event, actor, payload_json FROM audit_events"
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY id DESC LIMIT ?"
    params.append(int(limit))
    with connect() as conn:
        return [dict(r) for r in conn.execute(sql, params)]


# ===========================================================================
# Dropdowns / display queries.
# ===========================================================================


def dropdown_values() -> dict:
    with connect() as conn:
        return {
            "parties": [
                dict(r)
                for r in conn.execute(
                    "SELECT id, company_name, short_name, address, gstin, "
                    "place, state, state_code FROM parties ORDER BY company_name"
                )
            ],
            "vehicles": [
                r["vehicle_no"]
                for r in conn.execute(
                    "SELECT vehicle_no FROM vehicles ORDER BY vehicle_no"
                )
            ],
            "transporters": [
                r["name"]
                for r in conn.execute(
                    "SELECT name FROM transporters ORDER BY name"
                )
            ],
            "purchase_orders": [
                dict(r)
                for r in conn.execute(
                    "SELECT id, po_number, po_date, party_id "
                    "FROM purchase_orders ORDER BY id DESC"
                )
            ],
        }


def all_parties(include_inactive: bool = False) -> list[dict]:
    where = "" if include_inactive else "WHERE is_active = 1"
    with connect() as conn:
        return [
            dict(r)
            for r in conn.execute(f"SELECT * FROM parties {where} ORDER BY company_name")
        ]


def all_transporters(include_inactive: bool = False) -> list[dict]:
    where = "" if include_inactive else "WHERE is_active = 1"
    with connect() as conn:
        return [
            dict(r) for r in conn.execute(f"SELECT * FROM transporters {where} ORDER BY name")
        ]


def all_vehicles(include_inactive: bool = False) -> list[dict]:
    where = "" if include_inactive else "WHERE is_active = 1"
    with connect() as conn:
        return [
            dict(r) for r in conn.execute(f"SELECT * FROM vehicles {where} ORDER BY vehicle_no")
        ]


def all_purchase_orders(include_inactive: bool = False) -> list[dict]:
    where = "" if include_inactive else "WHERE po.is_active = 1"
    with connect() as conn:
        return [
            dict(r)
            for r in conn.execute(
                "SELECT po.id, p.company_name, p.gstin, po.party_id, "
                "po.po_number, po.po_date, po.is_active, po.created_at, po.updated_at "
                "FROM purchase_orders po JOIN parties p ON p.id = po.party_id "
                f"{where} "
                "ORDER BY po.id DESC"
            )
        ]


def transporter_for_vehicle(vehicle_no: str) -> str | None:
    vehicle_no = (vehicle_no or "").strip().upper()
    if not vehicle_no:
        return None
    with connect() as conn:
        row = conn.execute(
            "SELECT tr.name AS transporter_name FROM transactions t "
            "JOIN vehicles v ON v.id = t.vehicle_id "
            "JOIN transporters tr ON tr.id = t.transporter_id "
            "WHERE v.vehicle_no = ? ORDER BY t.id DESC LIMIT 1",
            (vehicle_no,),
        ).fetchone()
        return row["transporter_name"] if row else None


def transaction_history(limit: int = 100) -> list[dict]:
    with connect() as conn:
        return [
            dict(r)
            for r in conn.execute(
                "SELECT t.id, t.created_at, t.created_by, t.invoice_no, "
                "t.invoice_date, t.challan_no, t.rst_no, p.company_name, "
                "p.gstin, v.vehicle_no, tr.name AS transporter, "
                "po.po_number, po.po_date, t.gross_weight_kg, "
                "t.tare_weight_kg, t.net_weight_kg, t.gross_datetime, "
                "t.tare_datetime, t.dc_date, t.dc_time, t.rate_per_kg, "
                "t.gst_percent, t.taxable_value, t.grand_total, "
                "t.coa_mfg_date, t.coa_batch_no, t.coa_chlorine_result, "
                "t.coa_nvm_result, t.coa_moisture_result, t.coa_iron_result, "
                "t.output_wt_pdf, t.output_dc_pdf, t.output_invoice_pdf, "
                "t.output_coa_pdf, t.output_packet_pdf, t.output_eway_bill_file "
                "FROM transactions t "
                "JOIN parties p ON p.id = t.party_id "
                "JOIN vehicles v ON v.id = t.vehicle_id "
                "JOIN transporters tr ON tr.id = t.transporter_id "
                "LEFT JOIN purchase_orders po ON po.id = t.po_id "
                "ORDER BY t.id DESC LIMIT ?",
                (int(limit),),
            )
        ]


def table_as_csv_bytes(rows: list[dict]) -> bytes:
    if not rows:
        return b""
    sio = StringIO()
    writer = csv.DictWriter(sio, fieldnames=list(rows[0].keys()))
    writer.writeheader()
    writer.writerows(rows)
    return sio.getvalue().encode("utf-8")


# Helpers used outside this module.
__all__ = [
    "DB_PATH", "init_db", "connect",
    "upsert_party", "upsert_vehicle", "upsert_transporter", "upsert_po",
    "get_po_date", "get_party_by_id", "get_po_with_party_by_id",
    "find_pos_by_number", "purchase_orders_for_form",
    "create_auth_user", "get_auth_user_by_username", "get_auth_user_by_id",
    "auth_user_count", "record_successful_login", "bump_failed_attempts",
    "set_auth_user_active", "change_password", "admin_reset_user_for_change",
    "list_auth_users", "unlock_user",
    "last_transaction_before_or_on", "invoice_exists", "insert_transaction",
    "write_audit_event", "query_audit_events",
    "dropdown_values", "all_parties", "all_transporters", "all_vehicles",
    "all_purchase_orders", "transporter_for_vehicle", "transaction_history",
    "table_as_csv_bytes", "fmt_iso_datetime",
]


# ============================================================================
# Contacts (V9.3+) — email recipients for the "Email packet" feature.
# ============================================================================

def upsert_contact(
    *, name: str, email: str,
    company: str = "", role: str = "", notes: str = "",
    is_active: bool = True,
) -> int:
    """Insert or update by email. Returns contact id."""
    name  = (name or "").strip()
    email = (email or "").strip()
    if not name or not email:
        raise ValueError("name and email are required")
    now = _now_utc_iso()
    with connect() as conn:
        row = conn.execute(
            "SELECT id FROM contacts WHERE email = ? COLLATE NOCASE",
            (email,),
        ).fetchone()
        if row:
            conn.execute(
                "UPDATE contacts SET name=?, company=?, role=?, notes=?, "
                "is_active=?, updated_at=? WHERE id=?",
                (name, company or None, role or None, notes or None,
                 int(bool(is_active)), now, int(row["id"])),
            )
            return int(row["id"])
        cur = conn.execute(
            "INSERT INTO contacts(name, email, company, role, notes, "
            "is_active, created_at, updated_at) VALUES(?, ?, ?, ?, ?, ?, ?, ?)",
            (name, email, company or None, role or None, notes or None,
             int(bool(is_active)), now, now),
        )
        return int(cur.lastrowid)


def list_contacts(active_only: bool = True) -> list[dict]:
    """All contacts, sorted by name (case-insensitive)."""
    sql = "SELECT * FROM contacts"
    if active_only:
        sql += " WHERE is_active = 1"
    sql += " ORDER BY name COLLATE NOCASE"
    with connect() as conn:
        return [dict(r) for r in conn.execute(sql)]


def get_contact(contact_id: int) -> dict | None:
    with connect() as conn:
        row = conn.execute(
            "SELECT * FROM contacts WHERE id = ?", (int(contact_id),)
        ).fetchone()
        return dict(row) if row else None


def set_contact_active(contact_id: int, active: bool) -> None:
    now = _now_utc_iso()
    with connect() as conn:
        conn.execute(
            "UPDATE contacts SET is_active = ?, updated_at = ? WHERE id = ?",
            (int(bool(active)), now, int(contact_id)),
        )


def delete_contact(contact_id: int) -> None:
    """Hard delete. Use set_contact_active(False) for soft delete."""
    with connect() as conn:
        conn.execute("DELETE FROM contacts WHERE id = ?", (int(contact_id),))


# ============================================================================
# App config (V9.3+) — encrypted-at-rest key/value store for SMTP credentials.
# ============================================================================

def set_app_config(key: str, value: str, *, encrypted: bool, actor: str = "") -> None:
    """Store a config value. If encrypted=True, AES-256-GCM via master.key."""
    from .crypto import encrypt_str    # local import to avoid circular
    key = (key or "").strip()
    if not key:
        raise ValueError("key is required")
    now = _now_utc_iso()
    if encrypted:
        plain = "" if value is None else str(value)
        enc   = encrypt_str(plain) if plain else None
        cols  = (None, enc)
    else:
        cols  = (str(value) if value is not None else None, None)
    with connect() as conn:
        conn.execute(
            "INSERT INTO app_config(key, value, value_encrypted, updated_at, updated_by) "
            "VALUES(?, ?, ?, ?, ?) "
            "ON CONFLICT(key) DO UPDATE SET "
            "  value=excluded.value, value_encrypted=excluded.value_encrypted, "
            "  updated_at=excluded.updated_at, updated_by=excluded.updated_by",
            (key, cols[0], cols[1], now, actor or None),
        )


def get_app_config(key: str, *, encrypted: bool = False, default: str = "") -> str:
    """Read a config value. Returns default if missing."""
    from .crypto import decrypt_str
    with connect() as conn:
        row = conn.execute(
            "SELECT value, value_encrypted FROM app_config WHERE key = ?",
            (key,),
        ).fetchone()
    if not row:
        return default
    if encrypted:
        enc = row["value_encrypted"]
        if not enc:
            return default
        try:
            return decrypt_str(enc)
        except ValueError:
            log.exception("could not decrypt app_config key=%s", key)
            return default
    return row["value"] if row["value"] is not None else default


def all_app_config_keys() -> list[str]:
    with connect() as conn:
        return [r["key"] for r in conn.execute("SELECT key FROM app_config ORDER BY key")]


def delete_app_config(key: str) -> None:
    with connect() as conn:
        conn.execute("DELETE FROM app_config WHERE key = ?", (key,))


# ===========================================================================
# Master-data management (V9.4+) — admin edit / soft-delete / restore.
#
# Soft-delete = set is_active=0.  Historical transactions reference these rows
# by id and remain fully intact; the row simply disappears from the dropdowns.
# Hard delete is intentionally NOT offered for parties/vehicles/transporters/
# POs because it would orphan transaction foreign keys.
# ===========================================================================


def count_transactions_for_party(party_id: int) -> int:
    with connect() as conn:
        return int(conn.execute(
            "SELECT COUNT(*) FROM transactions WHERE party_id = ?", (int(party_id),)
        ).fetchone()[0])


def count_transactions_for_vehicle(vehicle_id: int) -> int:
    with connect() as conn:
        return int(conn.execute(
            "SELECT COUNT(*) FROM transactions WHERE vehicle_id = ?", (int(vehicle_id),)
        ).fetchone()[0])


def count_transactions_for_transporter(transporter_id: int) -> int:
    with connect() as conn:
        return int(conn.execute(
            "SELECT COUNT(*) FROM transactions WHERE transporter_id = ?",
            (int(transporter_id),)
        ).fetchone()[0])


def count_transactions_for_po(po_id: int) -> int:
    with connect() as conn:
        return int(conn.execute(
            "SELECT COUNT(*) FROM transactions WHERE po_id = ?", (int(po_id),)
        ).fetchone()[0])


# ── Party ────────────────────────────────────────────────────────────────────

def update_party(party_id: int, data: dict) -> None:
    """Edit a party by id (can change GSTIN, with a uniqueness guard)."""
    now = _now_utc_iso()
    gstin = data["gstin"].strip().upper()
    with connect() as conn:
        clash = conn.execute(
            "SELECT id FROM parties WHERE gstin = ? AND id <> ?",
            (gstin, int(party_id)),
        ).fetchone()
        if clash:
            raise ValueError(f"Another party already uses GSTIN {gstin}")
        conn.execute(
            "UPDATE parties SET company_name=?, short_name=?, address=?, gstin=?, "
            "place=?, state=?, state_code=?, updated_at=? WHERE id=?",
            (
                data["company_name"].strip().upper(),
                (data.get("short_name") or "").strip().upper(),
                data["address"].strip().upper(),
                gstin,
                data["place"].strip().upper(),
                data["state"].strip().upper(),
                str(data["state_code"]).strip(),
                now, int(party_id),
            ),
        )


def set_party_active(party_id: int, active: bool) -> None:
    with connect() as conn:
        conn.execute(
            "UPDATE parties SET is_active=?, updated_at=? WHERE id=?",
            (int(bool(active)), _now_utc_iso(), int(party_id)),
        )


# ── Vehicle ────────────────────────────────────────────────────────────────--

def update_vehicle(vehicle_id: int, vehicle_no: str) -> None:
    vehicle_no = vehicle_no.strip().upper()
    with connect() as conn:
        clash = conn.execute(
            "SELECT id FROM vehicles WHERE vehicle_no = ? AND id <> ?",
            (vehicle_no, int(vehicle_id)),
        ).fetchone()
        if clash:
            raise ValueError(f"Another vehicle already uses {vehicle_no}")
        conn.execute(
            "UPDATE vehicles SET vehicle_no=? WHERE id=?",
            (vehicle_no, int(vehicle_id)),
        )


def set_vehicle_active(vehicle_id: int, active: bool) -> None:
    with connect() as conn:
        conn.execute(
            "UPDATE vehicles SET is_active=? WHERE id=?",
            (int(bool(active)), int(vehicle_id)),
        )


# ── Transporter ────────────────────────────────────────────────────────────--

def update_transporter(transporter_id: int, name: str) -> None:
    name = name.strip().upper()
    with connect() as conn:
        clash = conn.execute(
            "SELECT id FROM transporters WHERE name = ? AND id <> ?",
            (name, int(transporter_id)),
        ).fetchone()
        if clash:
            raise ValueError(f"Another transporter already uses {name}")
        conn.execute(
            "UPDATE transporters SET name=? WHERE id=?",
            (name, int(transporter_id)),
        )


def set_transporter_active(transporter_id: int, active: bool) -> None:
    with connect() as conn:
        conn.execute(
            "UPDATE transporters SET is_active=? WHERE id=?",
            (int(bool(active)), int(transporter_id)),
        )


# ── Purchase order ────────────────────────────────────────────────────────--

def update_po(po_id: int, po_number: str, po_date_iso: str) -> None:
    po_number = po_number.strip().upper()
    with connect() as conn:
        row = conn.execute(
            "SELECT party_id FROM purchase_orders WHERE id=?", (int(po_id),)
        ).fetchone()
        if not row:
            raise ValueError(f"PO id {po_id} not found")
        clash = conn.execute(
            "SELECT id FROM purchase_orders WHERE party_id=? AND po_number=? AND id<>?",
            (int(row["party_id"]), po_number, int(po_id)),
        ).fetchone()
        if clash:
            raise ValueError(f"This party already has a PO {po_number}")
        conn.execute(
            "UPDATE purchase_orders SET po_number=?, po_date=?, updated_at=? WHERE id=?",
            (po_number, po_date_iso, _now_utc_iso(), int(po_id)),
        )


def set_po_active(po_id: int, active: bool) -> None:
    with connect() as conn:
        conn.execute(
            "UPDATE purchase_orders SET is_active=?, updated_at=? WHERE id=?",
            (int(bool(active)), _now_utc_iso(), int(po_id)),
        )


# ===========================================================================
# E-way bill folder configuration (admin-settable, single source of truth).
# Resolution order: DB app_config 'eway.folder'  ->  env/FY default.
# Both the Generate-tab scanner and the service-layer path validation use
# this, so a folder set in the UI is honoured everywhere.
# ===========================================================================

EWAY_FOLDER_CONFIG_KEY = "eway.folder"


def get_eway_folder() -> str:
    """Return the effective e-way bill folder.

    If an admin has set one in the UI it wins; otherwise fall back to the
    financial-year default computed in config.py (env var CHEMX_EWAY_BILL_DIR
    overrides that default).
    """
    from .config import EWAY_BILL_ROOT
    configured = get_app_config(EWAY_FOLDER_CONFIG_KEY, encrypted=False, default="")
    return configured.strip() if configured.strip() else str(EWAY_BILL_ROOT)


def set_eway_folder(path: str, *, actor: str = "") -> None:
    """Admin sets the e-way bill folder (stored in the DB)."""
    set_app_config(EWAY_FOLDER_CONFIG_KEY, path.strip(), encrypted=False, actor=actor)
