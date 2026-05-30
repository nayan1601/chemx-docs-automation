"""SMTP email sender for the ChemX dispatch packet — heavily instrumented.

Stdlib only (smtplib + email + ssl).  Works with Zoho Mail, ZeptoMail, Gmail,
Outlook/O365, Brevo, SendGrid, Amazon SES, Mailgun, or any SMTP relay.

LOGGING
-------
Every stage of every send is logged to ``logs/email.log`` (a dedicated rotating
file) AND the main ``logs/app.log``.  The trace covers:

    * config that will be used (host/port/mode/user — NEVER the password)
    * validation results (each rejected address / limit breach)
    * TCP connection (attempt, success, latency, server greeting)
    * STARTTLS negotiation
    * authentication (username only; success / failure with server code)
    * the SMTP envelope (From + every To/Cc/Bcc recipient)
    * per-recipient acceptance / refusal
    * the DATA phase (message size, attachment names + sizes)
    * final result (Message-ID, total latency) or the precise failure stage

An OPTIONAL wire-level trace of the raw SMTP protocol conversation can be
enabled with the environment variable ``CHEMX_SMTP_WIRE_DEBUG=1``.  Even then,
any line carrying authentication material is redacted before it is logged.

CREDENTIAL SAFETY
-----------------
The password is never logged, never put in an audit payload, and never appears
in the wire trace.  This is enforced by:
    * never passing the password to any log call
    * the ``_redact_wire`` filter on the optional debug trace
    * a unit test (TestEmailLoggingNoSecret) that greps the logs for the secret

Defensive limits (NOT configurable from the UI, to prevent the form being
weaponised as a spam relay):
    MAX_RECIPIENTS_PER_SEND = 20
    MAX_ATTACHMENT_BYTES    = 25 MB
    MAX_SUBJECT_LEN         = 250
    MAX_BODY_BYTES          = 1 MB
"""

from __future__ import annotations

import os
import re
import smtplib
import ssl
import time
from email.message import EmailMessage
from email.utils import formataddr, formatdate, make_msgid
from pathlib import Path
from typing import Iterable

from .logging_config import audit, get_logger

log = get_logger(__name__)


# ── Hard limits ──────────────────────────────────────────────────────────────
MAX_RECIPIENTS_PER_SEND = 20
MAX_ATTACHMENT_BYTES    = 25 * 1024 * 1024
MAX_SUBJECT_LEN         = 250
MAX_BODY_BYTES          = 1 * 1024 * 1024
DEFAULT_TIMEOUT_SECS    = 30

_EMAIL_RE = re.compile(
    r"^[a-zA-Z0-9._%+\-]+@[a-zA-Z0-9](?:[a-zA-Z0-9\-]{0,61}[a-zA-Z0-9])?"
    r"(?:\.[a-zA-Z0-9](?:[a-zA-Z0-9\-]{0,61}[a-zA-Z0-9])?)+$"
)


class EmailError(Exception):
    """Raised on any failure during SMTP send."""


# ── Credential-safe wire tracing ──────────────────────────────────────────────

_SMTP_VERBS = (
    "ehlo", "helo", "mail", "rcpt", "data", "quit", "rset",
    "noop", "starttls", "vrfy", "expn", "help",
)


def _redact_wire(text: str) -> str:
    """Redact any SMTP debug line that could carry authentication material.

    smtplib's debug output includes the AUTH command and, for AUTH LOGIN, the
    base64-encoded username and password on their own ``send:`` lines.  We
    redact:
      * anything containing 'AUTH'
      * any ``send:`` payload that is NOT a recognised SMTP verb (i.e. a bare
        base64 credential blob)
    """
    out_lines = []
    for raw in text.splitlines():
        low = raw.lower()
        if "auth" in low:
            out_lines.append("send: 'AUTH <redacted>'")
            continue
        # smtplib formats as  send: b'....'  or  send: '....'
        m = re.search(r"send:\s*b?['\"](.*)['\"]", raw, re.DOTALL)
        if m:
            payload = m.group(1).strip().lower()
            first = payload.split(" ", 1)[0].split("\\r", 1)[0]
            if first and first not in _SMTP_VERBS:
                # Not a known command -> likely a base64 credential line
                out_lines.append("send: '<redacted non-command line>'")
                continue
        out_lines.append(raw)
    return "\n".join(out_lines)


class _LoggingSMTP(smtplib.SMTP):
    """SMTP subclass routing the (redacted) protocol trace to our logger."""
    def _print_debug(self, *args):  # noqa: D401
        try:
            msg = " ".join(str(a) for a in args)
            log.debug("wire: %s", _redact_wire(msg))
        except Exception:
            pass


class _LoggingSMTP_SSL(smtplib.SMTP_SSL):
    """SMTP_SSL subclass routing the (redacted) protocol trace to our logger."""
    def _print_debug(self, *args):  # noqa: D401
        try:
            msg = " ".join(str(a) for a in args)
            log.debug("wire: %s", _redact_wire(msg))
        except Exception:
            pass


def _wire_debug_enabled() -> bool:
    return os.environ.get("CHEMX_SMTP_WIRE_DEBUG", "0") == "1"


# ── Helpers ──────────────────────────────────────────────────────────────────

def is_valid_email(addr: str) -> bool:
    """Quick structural validation. Not a full RFC 5321/5322 implementation."""
    if not addr or len(addr) > 254:
        return False
    return bool(_EMAIL_RE.match(addr.strip()))


def _normalize_address_list(addrs: Iterable[str] | None, *, kind: str) -> list[str]:
    """Strip whitespace, drop blanks, dedupe (case-insensitive), validate.

    Logs each rejected address so a bad recipient is easy to find in the log.
    """
    if not addrs:
        return []
    seen: set[str] = set()
    out: list[str] = []
    for a in addrs:
        a = (a or "").strip()
        if not a:
            continue
        if not is_valid_email(a):
            log.warning("email: rejecting invalid %s address: %r", kind, a)
            raise EmailError(f"Invalid email address: {a!r}")
        key = a.lower()
        if key in seen:
            log.debug("email: dropping duplicate %s address: %s", kind, a)
            continue
        seen.add(key)
        out.append(a)
    return out


def _fmt_addr_list(addrs: list[str]) -> str:
    return ", ".join(addrs) if addrs else "(none)"


# ── Main entry point ─────────────────────────────────────────────────────────

def send_email(
    *,
    smtp_host: str,
    smtp_port: int,
    smtp_user: str,
    smtp_password: str,
    smtp_mode: str = "starttls",
    timeout_secs: int = DEFAULT_TIMEOUT_SECS,
    from_addr: str,
    from_name: str = "",
    to_addrs: list[str] | None = None,
    cc_addrs: list[str] | None = None,
    bcc_addrs: list[str] | None = None,
    reply_to: str = "",
    subject: str = "",
    body_text: str = "",
    attachments: list[Path] | None = None,
    actor: str = "",
) -> dict:
    """Send a plain-text email with PDF attachments, logging every stage.

    Returns delivery metadata.  Raises EmailError on any failure.
    """
    t_start = time.monotonic()
    log.info(
        "email: ===== SEND REQUESTED by actor=%r =====",
        actor or "(unknown)",
    )
    smtp_mode = (smtp_mode or "starttls").lower().strip()
    log.info(
        "email: config | host=%s port=%s mode=%s user=%s pwd=%s from=%r name=%r reply_to=%r",
        smtp_host, smtp_port, smtp_mode,
        smtp_user or "(none)",
        ("set, %d chars" % len(smtp_password)) if smtp_password else "(none)",
        from_addr, from_name, reply_to or "(none)",
    )

    # ── Validate config ──────────────────────────────────────────────────────
    if smtp_mode not in ("starttls", "ssl", "none"):
        log.error("email: invalid smtp_mode=%r", smtp_mode)
        raise EmailError(f"smtp_mode must be 'starttls', 'ssl', or 'none' (got {smtp_mode!r})")
    if not smtp_host:
        log.error("email: smtp_host is empty")
        raise EmailError("smtp_host is required")
    if smtp_port < 1 or smtp_port > 65535:
        log.error("email: invalid smtp_port=%r", smtp_port)
        raise EmailError(f"smtp_port must be 1-65535 (got {smtp_port})")
    if not is_valid_email(from_addr):
        log.error("email: invalid from_addr=%r", from_addr)
        raise EmailError(f"Invalid from_addr: {from_addr!r}")

    # ── Validate + normalise recipients ──────────────────────────────────────
    log.debug("email: normalising recipient lists...")
    to_list  = _normalize_address_list(to_addrs,  kind="To")
    cc_list  = _normalize_address_list(cc_addrs,  kind="Cc")
    bcc_list = _normalize_address_list(bcc_addrs, kind="Bcc")
    log.info(
        "email: recipients | To[%d]=%s | Cc[%d]=%s | Bcc[%d]=%s",
        len(to_list),  _fmt_addr_list(to_list),
        len(cc_list),  _fmt_addr_list(cc_list),
        len(bcc_list), _fmt_addr_list(bcc_list),
    )
    if not (to_list or cc_list or bcc_list):
        log.error("email: no recipients supplied")
        raise EmailError("At least one recipient (To / Cc / Bcc) is required")
    total = len(to_list) + len(cc_list) + len(bcc_list)
    if total > MAX_RECIPIENTS_PER_SEND:
        log.error("email: too many recipients (%d > %d)", total, MAX_RECIPIENTS_PER_SEND)
        raise EmailError(f"Too many recipients ({total} > {MAX_RECIPIENTS_PER_SEND})")

    # ── Validate subject / body ──────────────────────────────────────────────
    subject = (subject or "").strip()
    if not subject:
        log.error("email: empty subject")
        raise EmailError("subject is required")
    if len(subject) > MAX_SUBJECT_LEN:
        log.error("email: subject too long (%d > %d)", len(subject), MAX_SUBJECT_LEN)
        raise EmailError(f"subject exceeds {MAX_SUBJECT_LEN} chars")
    body_bytes = len(body_text.encode("utf-8"))
    if body_bytes > MAX_BODY_BYTES:
        log.error("email: body too large (%d > %d bytes)", body_bytes, MAX_BODY_BYTES)
        raise EmailError(f"body exceeds {MAX_BODY_BYTES} bytes")
    log.debug("email: subject=%r (%d chars), body=%d bytes", subject, len(subject), body_bytes)

    # ── Validate attachments ─────────────────────────────────────────────────
    attachments = list(attachments or [])
    att_total_bytes = 0
    for path in attachments:
        p = Path(path)
        if not p.is_file():
            log.error("email: attachment not found: %s", p)
            raise EmailError(f"Attachment not found: {p}")
        size = p.stat().st_size
        att_total_bytes += size
        log.info("email: attachment | %s (%s bytes)", p.name, f"{size:,}")
    if att_total_bytes > MAX_ATTACHMENT_BYTES:
        log.error("email: attachments too large (%s > %s bytes)",
                  f"{att_total_bytes:,}", f"{MAX_ATTACHMENT_BYTES:,}")
        raise EmailError(
            f"Total attachments {att_total_bytes:,} bytes exceed "
            f"{MAX_ATTACHMENT_BYTES:,} bytes ({MAX_ATTACHMENT_BYTES//1024//1024} MB)"
        )
    if reply_to and not is_valid_email(reply_to):
        log.error("email: invalid reply_to=%r", reply_to)
        raise EmailError(f"Invalid reply_to: {reply_to!r}")
    log.info("email: validation passed | %d attachment(s), %s bytes total",
             len(attachments), f"{att_total_bytes:,}")

    # ── Build message ────────────────────────────────────────────────────────
    log.debug("email: building MIME message...")
    msg = EmailMessage()
    msg["From"] = formataddr((from_name, from_addr)) if from_name else from_addr
    if to_list:
        msg["To"] = ", ".join(to_list)
    if cc_list:
        msg["Cc"] = ", ".join(cc_list)
    if reply_to:
        msg["Reply-To"] = reply_to
    msg["Subject"]    = subject
    msg["Date"]       = formatdate(localtime=True)
    msg["Message-ID"] = make_msgid(domain=from_addr.split("@", 1)[-1])
    msg["X-Mailer"]   = "ChemX Transaction Documents"
    msg.set_content(body_text or "(no message body)")

    for path in attachments:
        p = Path(path)
        data = p.read_bytes()
        suffix = p.suffix.lower().lstrip(".") or "octet-stream"
        subtype = "pdf" if suffix == "pdf" else suffix
        msg.add_attachment(data, maintype="application", subtype=subtype, filename=p.name)
        log.debug("email: attached %s as application/%s (%d bytes)", p.name, subtype, len(data))
    log.info("email: message built | Message-ID=%s", msg["Message-ID"])

    # ── Connect + send, logging every stage ──────────────────────────────────
    envelope = to_list + cc_list + bcc_list
    ctx = ssl.create_default_context()
    wire = _wire_debug_enabled()
    if wire:
        log.debug("email: wire-level SMTP debug ENABLED (CHEMX_SMTP_WIRE_DEBUG=1)")

    def _mk_smtp():
        if smtp_mode == "ssl":
            cls = _LoggingSMTP_SSL if wire else smtplib.SMTP_SSL
            return cls(smtp_host, smtp_port, context=ctx, timeout=timeout_secs)
        cls = _LoggingSMTP if wire else smtplib.SMTP
        return cls(smtp_host, smtp_port, timeout=timeout_secs)

    refused: dict = {}
    try:
        t_conn = time.monotonic()
        log.info("email: STAGE connect | dialling %s:%d (mode=%s, timeout=%ds)...",
                 smtp_host, smtp_port, smtp_mode, timeout_secs)
        with _mk_smtp() as srv:
            if wire:
                srv.set_debuglevel(1)
            conn_ms = (time.monotonic() - t_conn) * 1000
            log.info("email: connected in %.0f ms", conn_ms)

            log.debug("email: STAGE ehlo")
            code, ehlo_resp = srv.ehlo()
            log.info("email: EHLO -> %s", code)

            if smtp_mode == "starttls":
                log.info("email: STAGE starttls | negotiating TLS...")
                srv.starttls(context=ctx)
                log.info("email: STARTTLS established")
                code, _ = srv.ehlo()
                log.debug("email: post-STARTTLS EHLO -> %s", code)

            if smtp_user:
                log.info("email: STAGE auth | authenticating as %s (password length=%d, NOT logged)",
                         smtp_user, len(smtp_password))
                t_auth = time.monotonic()
                srv.login(smtp_user, smtp_password)
                log.info("email: AUTH OK for %s in %.0f ms",
                         smtp_user, (time.monotonic() - t_auth) * 1000)
            else:
                log.info("email: STAGE auth | skipped (no username — anonymous relay)")

            log.info("email: STAGE data | sending message to %d envelope recipient(s): %s",
                     len(envelope), _fmt_addr_list(envelope))
            t_data = time.monotonic()
            refused = srv.send_message(msg, from_addr=from_addr, to_addrs=envelope)
            data_ms = (time.monotonic() - t_data) * 1000
            if refused:
                for addr, (rcode, rmsg) in refused.items():
                    log.warning("email: recipient REFUSED %s -> %s %r", addr, rcode, rmsg)
            log.info("email: DATA accepted by server in %.0f ms | refused=%d/%d",
                     data_ms, len(refused), len(envelope))

    except smtplib.SMTPAuthenticationError as exc:
        log.error("email: AUTH FAILED | user=%s host=%s:%d | smtp_code=%s | server=%r",
                  smtp_user, smtp_host, smtp_port, exc.smtp_code,
                  getattr(exc, "smtp_error", b""))
        raise EmailError(
            "SMTP authentication failed.  For Gmail use an App Password, "
            "for Office 365 ensure SMTP AUTH is enabled, for Zoho use an "
            "App Password if 2FA is on."
        ) from exc
    except smtplib.SMTPRecipientsRefused as exc:
        log.error("email: ALL RECIPIENTS REFUSED | %r", exc.recipients)
        raise EmailError(f"All recipients refused by SMTP server: {exc.recipients}") from exc
    except smtplib.SMTPSenderRefused as exc:
        log.error("email: SENDER REFUSED | sender=%s code=%s server=%r",
                  exc.sender, exc.smtp_code, getattr(exc, "smtp_error", b""))
        raise EmailError(f"Sender refused: {exc.sender} (code {exc.smtp_code})") from exc
    except smtplib.SMTPConnectError as exc:
        log.error("email: CONNECT ERROR | %s:%d | code=%s | %r",
                  smtp_host, smtp_port, getattr(exc, "smtp_code", "?"), exc)
        raise EmailError(f"Could not connect to {smtp_host}:{smtp_port}: {exc}") from exc
    except smtplib.SMTPServerDisconnected as exc:
        log.error("email: SERVER DISCONNECTED unexpectedly | %s:%d | %r",
                  smtp_host, smtp_port, exc)
        raise EmailError(f"SMTP server disconnected: {exc}") from exc
    except smtplib.SMTPException as exc:
        log.error("email: SMTP ERROR | %s:%d | %r", smtp_host, smtp_port, exc)
        raise EmailError(f"SMTP error: {exc}") from exc
    except (TimeoutError, ConnectionError, OSError) as exc:
        log.error("email: NETWORK ERROR | %s:%d | %r", smtp_host, smtp_port, exc)
        raise EmailError(
            f"Cannot connect to {smtp_host}:{smtp_port} — {exc}.  "
            "Check the SMTP host/port and the server firewall."
        ) from exc

    total_ms = (time.monotonic() - t_start) * 1000
    sent_meta = {
        "actor":       actor or "",
        "to":          to_list,
        "cc":          cc_list,
        "bcc":         bcc_list,
        "message_id":  msg["Message-ID"],
        "subject":     subject,
        "attachments": [Path(p).name for p in attachments],
        "att_bytes":   att_total_bytes,
        "refused":     {k: v[0] for k, v in refused.items()} if refused else {},
        "elapsed_ms":  round(total_ms, 1),
        "host":        smtp_host,
        "mode":        smtp_mode,
    }
    audit("email_sent", sent_meta)
    log.info(
        "email: ===== SENT OK ===== | Message-ID=%s | to=%d cc=%d bcc=%d | "
        "attachments=%d bytes=%s | total=%.0f ms",
        msg["Message-ID"], len(to_list), len(cc_list), len(bcc_list),
        len(attachments), f"{att_total_bytes:,}", total_ms,
    )
    return sent_meta


def smtp_smoke_test(
    *,
    smtp_host: str,
    smtp_port: int,
    smtp_user: str,
    smtp_password: str,
    smtp_mode: str = "starttls",
    timeout_secs: int = 10,
) -> str:
    """Connect + AUTH + NOOP only — does NOT send any email.

    Returns the SMTP server greeting on success, raises EmailError on failure.
    Every stage is logged to logs/email.log.
    """
    smtp_mode = (smtp_mode or "starttls").lower().strip()
    log.info("email: ===== TEST CONNECTION ===== | host=%s port=%s mode=%s user=%s pwd=%s",
             smtp_host, smtp_port, smtp_mode,
             smtp_user or "(none)",
             ("set, %d chars" % len(smtp_password)) if smtp_password else "(none)")
    ctx = ssl.create_default_context()
    wire = _wire_debug_enabled()

    def _mk():
        if smtp_mode == "ssl":
            cls = _LoggingSMTP_SSL if wire else smtplib.SMTP_SSL
            return cls(smtp_host, smtp_port, context=ctx, timeout=timeout_secs)
        cls = _LoggingSMTP if wire else smtplib.SMTP
        return cls(smtp_host, smtp_port, timeout=timeout_secs)

    try:
        t0 = time.monotonic()
        log.info("email: test | connecting to %s:%d...", smtp_host, smtp_port)
        with _mk() as srv:
            if wire:
                srv.set_debuglevel(1)
            greet_raw = srv.ehlo()[1]
            greet = greet_raw.decode("ascii", "replace").splitlines()[0] if greet_raw else ""
            log.info("email: test | connected in %.0f ms, greeting=%r",
                     (time.monotonic() - t0) * 1000, greet)
            if smtp_mode == "starttls":
                log.info("email: test | negotiating STARTTLS...")
                srv.starttls(context=ctx)
                srv.ehlo()
                log.info("email: test | STARTTLS OK")
            if smtp_user:
                log.info("email: test | authenticating as %s...", smtp_user)
                srv.login(smtp_user, smtp_password)
                log.info("email: test | AUTH OK")
            srv.noop()
            log.info("email: ===== TEST OK ===== | %s:%d mode=%s", smtp_host, smtp_port, smtp_mode)
            prefix = {"ssl": "SSL OK", "starttls": "STARTTLS OK", "none": "Plain OK"}[smtp_mode]
            return f"{prefix} — {greet}"
    except smtplib.SMTPAuthenticationError as exc:
        log.error("email: test AUTH FAILED | user=%s code=%s server=%r",
                  smtp_user, exc.smtp_code, getattr(exc, "smtp_error", b""))
        raise EmailError(f"AUTH failed: {exc}") from exc
    except smtplib.SMTPException as exc:
        log.error("email: test SMTP ERROR | %s:%d | %r", smtp_host, smtp_port, exc)
        raise EmailError(f"SMTP error: {exc}") from exc
    except (TimeoutError, ConnectionError, OSError) as exc:
        log.error("email: test NETWORK ERROR | %s:%d | %r", smtp_host, smtp_port, exc)
        raise EmailError(f"Connect failed to {smtp_host}:{smtp_port} — {exc}") from exc
