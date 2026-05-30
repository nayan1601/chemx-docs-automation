"""Symmetric encryption for secrets at rest — V9.1 (AES-256-GCM).

Upgrade from V9.0 (Fernet / AES-128-CBC + HMAC-SHA-256):
  - Key: 128-bit → 256-bit (NIST SP 800-131A, CNSA Suite)
  - Mode: CBC + HMAC → GCM (authenticated encryption, NIST SP 800-38D)
  - No padding oracle risk (GCM is stream-cipher based)
  - Legacy Fernet tokens (v9.0, prefix "gAAAAA") still decrypt transparently

Token format:  v2:<base64url(12-byte-nonce | ciphertext | 16-byte-GCM-tag)>
Master key:    secrets/master.key  — 32 raw bytes, url-safe-base64-encoded
Env override:  CHEMX_MASTER_KEY   — takes priority over the file
"""

from __future__ import annotations

import base64
import os

from cryptography.fernet import Fernet, InvalidToken as FernetInvalidToken
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from .config import MASTER_KEY_PATH, SECRETS_DIR
from .logging_config import get_logger

log = get_logger(__name__)

MASTER_KEY_ENV = "CHEMX_MASTER_KEY"
_GCM_PREFIX    = "v2:"
_NONCE_BYTES   = 12       # 96-bit nonce (NIST GCM recommendation)
_CACHED_KEY: bytes | None = None


# ── Key management ────────────────────────────────────────────────────────────

def _ensure_secrets_dir() -> None:
    SECRETS_DIR.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(SECRETS_DIR, 0o700)
    except (OSError, NotImplementedError):
        pass


def _b64decode(s: str | bytes) -> bytes:
    b = s if isinstance(s, bytes) else s.encode("ascii")
    return base64.urlsafe_b64decode(b + b"=" * (-len(b) % 4))


def ensure_master_key() -> bytes:
    """Return the 32-byte (256-bit) master key, generating on first call."""
    global _CACHED_KEY
    if _CACHED_KEY is not None:
        return _CACHED_KEY

    env_val = os.environ.get(MASTER_KEY_ENV, "").strip()
    if env_val:
        key = _b64decode(env_val)
        if len(key) != 32:
            raise ValueError(
                f"{MASTER_KEY_ENV} must decode to exactly 32 bytes (got {len(key)}). "
                "Generate with: python -c \"import os,base64; "
                "print(base64.urlsafe_b64encode(os.urandom(32)).decode())\""
            )
        _CACHED_KEY = key
        return key

    _ensure_secrets_dir()

    if MASTER_KEY_PATH.exists():
        raw = MASTER_KEY_PATH.read_bytes().strip()
        key = _b64decode(raw)
        if len(key) != 32:
            raise ValueError(
                f"{MASTER_KEY_PATH} contains {len(key)} bytes (need 32). "
                "Restore from backup or delete to regenerate (invalidates all TOTP secrets)."
            )
        _CACHED_KEY = key
        return key

    # First run: generate 256-bit key
    key = os.urandom(32)
    MASTER_KEY_PATH.write_bytes(base64.urlsafe_b64encode(key) + b"\n")
    try:
        os.chmod(MASTER_KEY_PATH, 0o600)
    except (OSError, NotImplementedError):
        pass
    log.warning(
        "Generated NEW AES-256-GCM master key at %s — "
        "BACK UP THIS FILE IMMEDIATELY. Losing it makes all TOTP secrets unreadable.",
        MASTER_KEY_PATH,
    )
    _CACHED_KEY = key
    return key


def reset_cache_for_tests() -> None:
    global _CACHED_KEY
    _CACHED_KEY = None


# ── Public API ────────────────────────────────────────────────────────────────

def encrypt_str(plaintext: str) -> str:
    """Encrypt with AES-256-GCM. Returns a 'v2:<base64url>' token."""
    if plaintext is None:
        raise ValueError("Cannot encrypt None")
    key    = ensure_master_key()
    nonce  = os.urandom(_NONCE_BYTES)
    ct     = AESGCM(key).encrypt(nonce, plaintext.encode("utf-8"), None)
    return _GCM_PREFIX + base64.urlsafe_b64encode(nonce + ct).decode("ascii")


def decrypt_str(token: str) -> str:
    """Decrypt a v2 AES-256-GCM token (or a legacy Fernet token from V9.0).

    Raises ValueError if tampered or wrong key.
    """
    if not token:
        raise ValueError("Cannot decrypt empty token")

    if token.startswith(_GCM_PREFIX):
        key = ensure_master_key()
        try:
            raw   = _b64decode(token[len(_GCM_PREFIX):])
            nonce, ct = raw[:_NONCE_BYTES], raw[_NONCE_BYTES:]
            return AESGCM(key).decrypt(nonce, ct, None).decode("utf-8")
        except Exception as exc:
            raise ValueError(
                "AES-256-GCM decryption failed: token tampered or master key changed."
            ) from exc

    # Legacy V9.0 Fernet token — decrypt transparently
    if token.startswith("gAAAAA"):
        log.warning("Decrypting legacy Fernet (V9.0) token; will re-encrypt as AES-256-GCM on next write.")
        key = ensure_master_key()
        try:
            f = Fernet(base64.urlsafe_b64encode(key))
            return f.decrypt(token.encode("ascii")).decode("utf-8")
        except (FernetInvalidToken, Exception) as exc:
            raise ValueError("Legacy Fernet decryption failed: wrong key or corrupt token.") from exc

    raise ValueError(f"Unknown token format: {token[:20]!r}")
