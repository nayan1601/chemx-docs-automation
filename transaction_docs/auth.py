"""Authentication primitives — V9.1 (Argon2id + AES-256-GCM TOTP).

Upgrades from V9.0
──────────────────
Password hashing:  bcrypt (cost 12) → **Argon2id** (64 MB memory, 3 iter, 4 threads)

Why Argon2id over bcrypt
────────────────────────
* OWASP Password Storage Cheat Sheet top recommendation (2023-present).
* PHC (Password Hashing Competition) winner.
* Memory-hard: a GPU with 10 000 cores can attack bcrypt 10 000× faster than
  a single CPU; Argon2id's 64 MB memory requirement erases most of that
  parallelism advantage (each attack thread needs 64 MB of RAM).
* Side-channel resistance: the "id" variant (Argon2id) resists both
  time-memory trade-offs (Argon2i) and GPU attacks (Argon2d).
* NIST SP 800-63B §5.1.1.2 allows memory-hard KDFs for credential storage.

Parameters (OWASP minimum 2024)
  time_cost   = 3     iterations  (minimum 2)
  memory_cost = 65536 kibibytes   (64 MB, minimum 19 MB)
  parallelism = 4     threads
  hash_len    = 32    bytes output
  salt_len    = 16    bytes (auto-generated per hash)

Migration path from V9.0 bcrypt hashes
───────────────────────────────────────
The ``password_algo`` column in ``auth_users`` stores the algorithm used.
On login, if the stored hash is a bcrypt hash (``password_algo='bcrypt-2b'``),
it is verified against bcrypt, then the password is transparently re-hashed
with Argon2id and the column is updated.  This is a zero-downtime migration.

TOTP encryption
───────────────
Now uses AES-256-GCM via ``transaction_docs.crypto`` (upgraded from V9.0
Fernet / AES-128-CBC).  Legacy V9.0 Fernet tokens are still decryptable.
"""

from __future__ import annotations

import os
import re
import secrets
import time
import unicodedata

import bcrypt as _bcrypt   # legacy-hash verification during Argon2id migration
from datetime import datetime, timezone
from typing import Optional

import pyotp

from . import database as db
from .crypto import decrypt_str, encrypt_str
from .logging_config import audit, get_logger

log = get_logger(__name__)

# ── Argon2id parameters ───────────────────────────────────────────────────────
# Import here so we get a clear ImportError if argon2-cffi isn't installed.
try:
    from argon2 import PasswordHasher
    from argon2.exceptions import VerifyMismatchError, VerificationError, InvalidHashError
    from argon2.low_level import Type as Argon2Type

    _PH = PasswordHasher(
        time_cost=3,
        memory_cost=65536,   # 64 MiB (OWASP recommended minimum: 19 MiB)
        parallelism=4,
        hash_len=32,
        salt_len=16,
        type=Argon2Type.ID,  # Argon2id (side-channel + GPU resistant)
    )
    ARGON2_AVAILABLE = True
except ImportError:
    ARGON2_AVAILABLE = False
    log.warning("argon2-cffi not installed — falling back to bcrypt. "
                "Run: pip install argon2-cffi")

# ── Tunables ──────────────────────────────────────────────────────────────────
BCRYPT_MAX_BYTES    = 72
MIN_PASSWORD_LEN    = int(os.getenv("CHEMX_MIN_PASSWORD_LEN", "10"))
APP_ISSUER          = os.getenv("DOC_APP_2FA_ISSUER", "ChemX Transaction Docs")
TOTP_REPLAY_SECS    = int(os.getenv("CHEMX_TOTP_REPLAY_WINDOW_S", "90"))

_LOCKOUT_TIERS: list[tuple[int, int]] = [
    (int(os.getenv("CHEMX_LOCKOUT_T1_FAILS", "5")),  int(os.getenv("CHEMX_LOCKOUT_T1_SECS", "60"))),
    (int(os.getenv("CHEMX_LOCKOUT_T2_FAILS", "10")), int(os.getenv("CHEMX_LOCKOUT_T2_SECS", "900"))),
    (int(os.getenv("CHEMX_LOCKOUT_T3_FAILS", "15")), int(os.getenv("CHEMX_LOCKOUT_T3_SECS", "3600"))),
]

_HAS_UPPER  = re.compile(r"[A-Z]")
_HAS_LOWER  = re.compile(r"[a-z]")
_HAS_DIGIT  = re.compile(r"\d")
_HAS_SYMBOL = re.compile(r"[^A-Za-z0-9]")


# ── Helpers ───────────────────────────────────────────────────────────────────

def normalize_username(value: str) -> str:
    return unicodedata.normalize("NFKC", value or "").strip().casefold()


def assess_password_strength(password: str) -> tuple[bool, str]:
    if not password:
        return False, "Password is required"
    if len(password) < MIN_PASSWORD_LEN:
        return False, f"Password must be at least {MIN_PASSWORD_LEN} characters"
    if len(password.encode("utf-8")) > 1000:
        return False, "Password is too long"
    classes = sum([
        bool(_HAS_UPPER.search(password)),
        bool(_HAS_LOWER.search(password)),
        bool(_HAS_DIGIT.search(password)),
        bool(_HAS_SYMBOL.search(password)),
    ])
    if classes < 3:
        return False, "Password must include at least 3 of: uppercase, lowercase, digit, symbol"
    return True, "OK"


# ── Password hashing — Argon2id primary, bcrypt legacy ───────────────────────

def hash_password(password: str) -> tuple[str, str]:
    """Hash a password. Returns (hash_string, algo_string).

    Uses Argon2id if available, bcrypt otherwise.
    """
    ok, msg = assess_password_strength(password)
    if not ok:
        raise ValueError(msg)
    if ARGON2_AVAILABLE:
        return _PH.hash(password), "argon2id"
    # bcrypt fallback
    pw_bytes = password.encode("utf-8")[:BCRYPT_MAX_BYTES]
    return _bcrypt.hashpw(pw_bytes, _bcrypt.gensalt()).decode("utf-8"), "bcrypt-2b"


def verify_password(password: str, password_hash: str, algo: str = "argon2id") -> bool:
    """Verify a password against its hash. Algo-dispatching."""
    try:
        if algo == "argon2id" and ARGON2_AVAILABLE:
            return _PH.verify(password_hash, password)
        # bcrypt (legacy or fallback)
        pw_bytes = password.encode("utf-8")[:BCRYPT_MAX_BYTES]
        return _bcrypt.checkpw(pw_bytes, password_hash.encode("utf-8"))
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False
    except Exception:
        log.exception("password verification internal error")
        return False


def _needs_rehash(password_hash: str, algo: str) -> bool:
    """True if the hash should be upgraded to the current algorithm."""
    if algo != "argon2id" and ARGON2_AVAILABLE:
        return True
    if algo == "argon2id" and ARGON2_AVAILABLE:
        try:
            return _PH.check_needs_rehash(password_hash)
        except Exception:
            return False
    return False


# ── TOTP ──────────────────────────────────────────────────────────────────────

def generate_totp_secret() -> str:
    return pyotp.random_base32()


def provisioning_uri(username: str, secret: str) -> str:
    return pyotp.TOTP(secret).provisioning_uri(name=username, issuer_name=APP_ISSUER)


def verify_totp(secret: str, code: str) -> bool:
    clean = (code or "").strip().replace(" ", "").replace("-", "")
    if not clean.isdigit() or len(clean) not in (6, 8):
        return False
    try:
        return bool(pyotp.TOTP(secret).verify(clean, valid_window=1))
    except Exception:
        return False


# ── User management ───────────────────────────────────────────────────────────

def create_user(
    username: str,
    password: str,
    full_name: str = "",
    role: str = "operator",
    is_active: bool = True,
    must_change_password: bool = False,
    email: str | None = None,
) -> dict:
    username = normalize_username(username)
    if not username:
        raise ValueError("Username cannot be blank")
    if role not in ("admin", "operator", "viewer"):
        raise ValueError("role must be admin, operator, or viewer")

    secret_plain  = generate_totp_secret()
    pw_hash, algo = hash_password(password)
    secret_enc    = encrypt_str(secret_plain)

    user_id = db.create_auth_user(
        username=username,
        password_hash=pw_hash,
        full_name=(full_name or username).strip(),
        role=role,
        totp_secret_encrypted=secret_enc,
        is_active=is_active,
        must_change_password=must_change_password,
        email=email or None,
    )
    # patch algo column
    _set_algo(user_id, algo)

    audit("auth_user_created", {
        "user_id": user_id, "username": username, "role": role,
        "algo": algo, "must_change_password": must_change_password,
    })
    return {
        "id": user_id, "username": username,
        "full_name": full_name or username,
        "role": role, "email": email,
        "totp_secret": secret_plain,
        "provisioning_uri": provisioning_uri(username, secret_plain),
    }


def _set_algo(user_id: int, algo: str) -> None:
    """Persist the password algorithm in the auth_users row."""
    try:
        with db.connect() as conn:
            conn.execute(
                "UPDATE auth_users SET password_algo=? WHERE id=?",
                (algo, int(user_id)),
            )
    except Exception:
        log.exception("could not set password_algo for user_id=%s", user_id)


def admin_reset_password(user_id: int, new_password: str, actor: str) -> None:
    pw_hash, algo = hash_password(new_password)
    db.admin_reset_user_for_change(int(user_id), pw_hash)
    _set_algo(user_id, algo)
    audit("auth_user_password_reset_by_admin", {"user_id": int(user_id), "actor": actor, "algo": algo})


def change_own_password(user_id: int, current: str, new: str) -> None:
    user = db.get_auth_user_by_id(int(user_id))
    if not user:
        raise ValueError("User not found")
    full = db.get_auth_user_by_username(user["username"])
    algo = full.get("password_algo", "bcrypt-2b") if full else "bcrypt-2b"
    if not full or not verify_password(current, full["password_hash"], algo):
        raise ValueError("Current password is incorrect")
    if current == new:
        raise ValueError("New password must differ from the current one")
    pw_hash, new_algo = hash_password(new)
    db.change_password(int(user_id), pw_hash, must_change_again=False)
    _set_algo(user_id, new_algo)
    audit("auth_user_password_changed_self", {"user_id": int(user_id), "algo": new_algo})


def set_user_active(user_id: int, active: bool, actor: str) -> None:
    db.set_auth_user_active(int(user_id), bool(active))
    audit("auth_user_active_set", {"user_id": int(user_id), "active": bool(active), "actor": actor})


def unlock_user(user_id: int, actor: str) -> None:
    db.unlock_user(int(user_id))
    audit("auth_user_unlocked", {"user_id": int(user_id), "actor": actor})


# ── Lockout helpers ───────────────────────────────────────────────────────────

def _lockout_window(fails: int) -> int:
    cooldown = 0
    for threshold, secs in _LOCKOUT_TIERS:
        if fails >= threshold:
            cooldown = max(cooldown, secs)
    return cooldown


def _is_locked(user: dict) -> tuple[bool, Optional[datetime]]:
    raw = user.get("locked_until")
    if not raw:
        return False, None
    try:
        dt = datetime.fromisoformat(raw)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return datetime.now(timezone.utc) < dt, dt
    except (TypeError, ValueError):
        return False, None


# ── Authentication flow ───────────────────────────────────────────────────────

# Sentinel hashes for constant-time "user not found" path
_DUMMY_ARGON2 = (
    "$argon2id$v=19$m=65536,t=3,p=4"
    "$AAAAAAAAAAAAAAAAAAAAAA"
    "$AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"
)
_DUMMY_BCRYPT = "$2b$12$" + "x" * 53


def authenticate_password(username: str, password: str) -> Optional[dict]:
    """Step 1 of login. Transparent Argon2id re-hash on bcrypt users."""
    username = normalize_username(username)
    user     = db.get_auth_user_by_username(username)

    if not user or not int(user.get("is_active", 0)):
        audit("login_failed", {"username": username, "reason": "not_found_or_inactive"})
        # Constant-time dummy check
        if ARGON2_AVAILABLE:
            try:
                _PH.verify(_DUMMY_ARGON2, password)
            except Exception:
                pass
        else:
            _bcrypt.checkpw(password.encode()[:BCRYPT_MAX_BYTES], _DUMMY_BCRYPT.encode())
        return None

    locked, locked_until = _is_locked(user)
    if locked:
        audit("login_locked", {"username": username, "locked_until": str(locked_until)})
        return None

    algo = user.get("password_algo", "bcrypt-2b")
    if not verify_password(password, user["password_hash"], algo):
        new_count = int(user.get("failed_attempts", 0)) + 1
        cooldown  = _lockout_window(new_count)
        until_iso = None
        if cooldown:
            until_iso = datetime.fromtimestamp(
                time.time() + cooldown, tz=timezone.utc
            ).isoformat()
        db.bump_failed_attempts(username, new_count, until_iso)
        audit("login_failed", {"username": username, "reason": "bad_password",
                               "failed_attempts": new_count, "cooldown_secs": cooldown})
        return None

    # Transparent hash upgrade: bcrypt → Argon2id
    if _needs_rehash(user["password_hash"], algo):
        try:
            new_hash, new_algo = hash_password(password)
            db.change_password(int(user["id"]), new_hash, must_change_again=False)
            _set_algo(user["id"], new_algo)
            log.info("Transparently re-hashed password for user=%s: %s → %s", username, algo, new_algo)
        except Exception:
            log.exception("transparent re-hash failed for user=%s", username)

    audit("login_password_ok", {"username": username})
    return user


def authenticate_totp(user: dict, code: str) -> bool:
    """Step 2 of login. Anti-replay + lockout-aware."""
    clean    = (code or "").strip().replace(" ", "").replace("-", "")
    username = normalize_username(user.get("username", ""))

    # Anti-replay: reject reuse of the last accepted code within the window
    last_code = user.get("last_totp_code") or ""
    last_at   = user.get("last_totp_at") or ""
    if clean and last_code and clean == last_code and last_at:
        try:
            dt = datetime.fromisoformat(last_at)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            if 0 <= (datetime.now(timezone.utc) - dt).total_seconds() < TOTP_REPLAY_SECS:
                audit("login_2fa_replay_blocked", {"username": username})
                return False
        except ValueError:
            pass

    try:
        secret_plain = decrypt_str(user["totp_secret_encrypted"])
    except ValueError:
        log.exception("could not decrypt TOTP secret for user=%s", username)
        return False

    ok = verify_totp(secret_plain, clean)
    audit("login_2fa_" + ("ok" if ok else "failed"), {"username": username})

    if ok:
        db.record_successful_login(
            user_id=int(user["id"]),
            last_totp_code=clean,
            last_totp_at=datetime.now(timezone.utc).isoformat(),
        )
    else:
        new_count = int(user.get("failed_attempts", 0)) + 1
        cooldown  = _lockout_window(new_count)
        until_iso = (
            datetime.fromtimestamp(time.time() + cooldown, tz=timezone.utc).isoformat()
            if cooldown else None
        )
        db.bump_failed_attempts(username, new_count, until_iso)

    return ok


def make_temp_password(length: int = 14) -> str:
    """Generate a strong temp password guaranteed to satisfy the policy."""
    pools  = ["ABCDEFGHJKLMNPQRSTUVWXYZ", "abcdefghjkmnpqrstuvwxyz",
              "23456789", "!@#$%^&*-_=+"]
    chars  = [secrets.choice(p) for p in pools]
    union  = "".join(pools)
    chars += [secrets.choice(union) for _ in range(max(0, length - len(pools)))]
    secrets.SystemRandom().shuffle(chars)
    return "".join(chars)
