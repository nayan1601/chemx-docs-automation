"""Logging + audit-trail setup.

We deliberately keep three concentric logging surfaces:

* ``logs/app.log`` — everything (DEBUG and above), rotating.
* ``logs/errors.log`` — errors only, kept longer.
* ``logs/audit.jsonl`` — newline-delimited JSON of every security-relevant
  event (login, lockout, transaction generated, party/PO change).

Audit events use a separate file in JSON-Lines because they need to be
machine-parsable for compliance review.  They are NEVER routed through the
text formatter — losing structure in an audit log is unacceptable.
"""

from __future__ import annotations

import json
import logging
import logging.handlers
from datetime import datetime, timezone

from .config import LOG_DIR

LOG_DIR.mkdir(parents=True, exist_ok=True)


def _make_formatter() -> logging.Formatter:
    """Return the shared text formatter used by both rotating handlers."""
    return logging.Formatter(
        fmt="%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )


def setup_logging() -> None:
    """Idempotently configure the root logger.

    Safe to call from every entry point — subsequent calls are no-ops because
    we check for existing handlers first.
    """
    root = logging.getLogger()
    if root.handlers:
        return
    root.setLevel(logging.DEBUG)
    formatter = _make_formatter()
    for name, level in [
        ("app.log", logging.DEBUG),
        ("errors.log", logging.ERROR),
    ]:
        handler = logging.handlers.RotatingFileHandler(
            LOG_DIR / name, maxBytes=5_000_000, backupCount=10, encoding="utf-8"
        )
        handler.setFormatter(formatter)
        handler.setLevel(level)
        root.addHandler(handler)
    console = logging.StreamHandler()
    console.setFormatter(formatter)
    console.setLevel(logging.INFO)
    root.addHandler(console)

    # Dedicated email log: a focused, full-DEBUG trace of the email subsystem
    # (connection, STARTTLS, AUTH, per-recipient, send, failures).  Kept apart
    # from app.log so an operator can hand "logs/email.log" to support without
    # wading through everything else.  Passwords are NEVER written here.
    email_handler = logging.handlers.RotatingFileHandler(
        LOG_DIR / "email.log", maxBytes=5_000_000, backupCount=10, encoding="utf-8"
    )
    email_handler.setFormatter(formatter)
    email_handler.setLevel(logging.DEBUG)
    # Only records from the email subsystem land here.
    email_handler.addFilter(logging.Filter("transaction_docs.email_sender"))
    logging.getLogger("transaction_docs.email_sender").addHandler(email_handler)



def get_logger(name: str) -> logging.Logger:
    """Return a configured logger; sets up handlers on first call."""
    setup_logging()
    return logging.getLogger(name)


def audit(event: str, payload: dict) -> None:
    """Append a single JSON-Lines record to the audit log AND the DB table.

    Every audit record carries a UTC ISO timestamp, the event name, and the
    full payload dict.  ``payload`` should never contain raw passwords, TOTP
    secrets, or password hashes — call sites are responsible for not leaking
    them.

    Both sinks are best-effort.  A failure in either does not raise.
    """
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    record = {
        "ts": datetime.now(timezone.utc).isoformat(),
        "event": event,
        "payload": payload,
    }

    # Sink 1: JSON-Lines file (always present)
    try:
        path = LOG_DIR / "audit.jsonl"
        with path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False, default=str) + "\n")
    except Exception:
        logging.getLogger(__name__).exception("failed to write audit.jsonl")

    # Sink 2: DB audit_events table (mirrored so admin Audit tab shows it).
    # Local import to avoid a circular import at module load.
    try:
        from . import database as _db
        actor = ""
        if isinstance(payload, dict):
            actor = (payload.get("actor") or payload.get("username") or "") or ""
        _db.write_audit_event(event, actor or None, payload)
    except Exception:
        # DB sink is best-effort — never break the calling code if it fails.
        logging.getLogger(__name__).exception("failed to mirror audit to DB")
