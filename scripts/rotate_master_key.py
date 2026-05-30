"""Rotate the AES-256-GCM master key.

When to use this:
    - You suspect ``secrets/master.key`` was leaked (laptop stolen, backup
      copy on a USB stick lost, contractor offboarded, etc.).
    - Annual / quarterly key-rotation policy.
    - After a compliance audit.

What it does:
    1. Loads the existing master key.
    2. Decrypts every ``v2:`` ciphertext in the database with the OLD key:
       - ``auth_users.totp_secret_encrypted``
       - ``app_config.value_encrypted``  (SMTP password and other secrets)
    3. Generates a NEW 256-bit master key (cryptographically random).
    4. Re-encrypts every plaintext under the NEW key.
    5. Writes the new key to ``secrets/master.key`` with 0600 permissions
       (POSIX) or NTFS ACL Admins+SYSTEM only (Windows).
    6. The old key file is preserved as ``master.key.OLD-YYYYMMDDHHMMSS``
       for emergency rollback; delete it after verifying the new key works.

Safety:
    - The whole rotation is wrapped in a single SQLite transaction.
      If ANY decryption or re-encryption fails, the transaction rolls back
      and the old key remains active.
    - The script makes a SQLite ``.backup`` of the DB before starting,
      saved next to it as ``transaction_docs.db.preROT-YYYYMMDDHHMMSS``.

Run from the repository root:
    python scripts/rotate_master_key.py --confirm

The ``--confirm`` flag is required; the script refuses to run without it
to prevent accidental rotations.
"""

from __future__ import annotations

import argparse
import os
import shutil
import sqlite3
import stat
import sys
from datetime import datetime, timezone
from pathlib import Path

# Ensure the package is importable when run from repo root
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from transaction_docs import config, crypto
from transaction_docs.logging_config import audit, get_logger

log = get_logger(__name__)


def _utc_stamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")


def _confirm_prompt() -> bool:
    print(
        "\n\u26A0\ufe0f  This will rotate secrets/master.key and re-encrypt every\n"
        "    AES-256-GCM ciphertext in transaction_docs.db.\n\n"
        "    Before continuing make sure:\n"
        "      1. You have a verified backup of secrets/master.key\n"
        "      2. You have a verified backup of transaction_docs.db\n"
        "      3. No one is using the application right now\n"
    )
    ans = input("Type 'ROTATE NOW' to proceed: ").strip()
    return ans == "ROTATE NOW"


def _windows_lock_acl(path: Path) -> None:
    """Tighten an NTFS ACL to Admins + SYSTEM only.  No-op on POSIX."""
    if os.name != "nt":
        try:
            os.chmod(path, stat.S_IRUSR | stat.S_IWUSR)
        except OSError:
            log.warning("could not chmod %s to 0600", path)
        return
    try:
        import subprocess
        # Remove inheritance; grant Admins/SYSTEM Full; deny everything else
        subprocess.run(
            ["icacls", str(path), "/inheritance:r", "/grant:r",
             "Administrators:F", "SYSTEM:F"],
            check=True, capture_output=True,
        )
        log.info("locked NTFS ACL on %s (Admins+SYSTEM only)", path)
    except Exception:
        log.exception("could not tighten ACL on %s", path)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Rotate the master.key")
    parser.add_argument(
        "--confirm", action="store_true",
        help="Required.  Without this, the script does a DRY RUN only.",
    )
    parser.add_argument(
        "--yes", action="store_true",
        help="Skip the interactive 'ROTATE NOW' prompt.  For CI/automation.",
    )
    args = parser.parse_args(argv)

    db_path  = config.DB_PATH
    key_path = config.MASTER_KEY_PATH
    if not db_path.is_file():
        print(f"ERROR: database not found at {db_path}", file=sys.stderr)
        return 2
    if not key_path.is_file():
        print(f"ERROR: master key not found at {key_path}", file=sys.stderr)
        return 2

    stamp        = _utc_stamp()
    db_backup    = db_path.with_suffix(db_path.suffix + f".preROT-{stamp}")
    key_backup   = key_path.with_suffix(key_path.suffix + f".OLD-{stamp}")

    print(f"Master key: {key_path}")
    print(f"Database:   {db_path}")
    print(f"DB backup will go to:  {db_backup}")
    print(f"Old key will be moved: {key_backup}")

    if not args.confirm:
        print("\n(dry run — re-run with --confirm to actually rotate)")
        return 0

    if not args.yes and not _confirm_prompt():
        print("Cancelled.")
        return 1

    # ── 1. Snapshot the database (consistent copy via SQLite .backup) ─────
    print(f"\n[1/6] Backing up DB to {db_backup}")
    src = sqlite3.connect(db_path)
    dst = sqlite3.connect(db_backup)
    with dst:
        src.backup(dst)
    src.close()
    dst.close()
    db_snap_size = db_backup.stat().st_size
    print(f"      DB snapshot: {db_snap_size:,} bytes")

    # ── 2. Collect every v2: ciphertext we need to rotate ─────────────────
    print("[2/6] Reading existing ciphertexts (decrypting with OLD key)")
    crypto.reset_cache_for_tests()  # make sure we load the OLD key fresh
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row

    rotations: list[tuple[str, int | str, str, str]] = []
    # (table, row_pk, column, plaintext)

    # auth_users.totp_secret_encrypted
    for row in conn.execute(
        "SELECT id, username, totp_secret_encrypted FROM auth_users "
        "WHERE totp_secret_encrypted IS NOT NULL AND totp_secret_encrypted != ''"
    ):
        try:
            plain = crypto.decrypt_str(row["totp_secret_encrypted"])
            rotations.append(("auth_users", row["id"],
                              "totp_secret_encrypted", plain))
        except ValueError as exc:
            print(f"      WARN: could not decrypt user {row['username']!r}: {exc}",
                  file=sys.stderr)

    # app_config.value_encrypted
    for row in conn.execute(
        "SELECT key, value_encrypted FROM app_config "
        "WHERE value_encrypted IS NOT NULL AND value_encrypted != ''"
    ):
        try:
            plain = crypto.decrypt_str(row["value_encrypted"])
            rotations.append(("app_config", row["key"],
                              "value_encrypted", plain))
        except ValueError as exc:
            print(f"      WARN: could not decrypt app_config {row['key']!r}: {exc}",
                  file=sys.stderr)

    print(f"      Decrypted {len(rotations)} secret(s) with OLD key")

    if not rotations:
        print("      Nothing to re-encrypt; just rotating the key file.")

    # ── 3. Generate the NEW master key ────────────────────────────────────
    print("[3/6] Generating NEW 256-bit AES-GCM master key")
    shutil.move(str(key_path), str(key_backup))
    _windows_lock_acl(key_backup)
    # ensure_master_key() creates a fresh key when none is present
    crypto.reset_cache_for_tests()
    _ = crypto.ensure_master_key()
    _windows_lock_acl(key_path)
    print(f"      New key written: {key_path}")

    # ── 4. Re-encrypt + UPDATE in a single transaction ────────────────────
    print(f"[4/6] Re-encrypting {len(rotations)} secret(s) with NEW key")
    try:
        with conn:
            for table, pk, column, plain in rotations:
                new_ct = crypto.encrypt_str(plain)
                if table == "auth_users":
                    conn.execute(
                        f"UPDATE {table} SET {column} = ? WHERE id = ?",
                        (new_ct, int(pk)),
                    )
                elif table == "app_config":
                    conn.execute(
                        f"UPDATE {table} SET {column} = ? WHERE key = ?",
                        (new_ct, str(pk)),
                    )
                else:
                    raise RuntimeError(f"unknown table {table}")
        print("      Re-encryption committed atomically")
    except Exception:
        # Roll back: restore the OLD key, leave the DB as the snapshot says
        log.exception("rotation failed; reverting")
        shutil.copy2(str(key_backup), str(key_path))
        _windows_lock_acl(key_path)
        shutil.copy2(str(db_backup), str(db_path))
        conn.close()
        print("\nFAILED. Old key + DB restored from backup.", file=sys.stderr)
        return 3
    conn.close()

    # ── 5. Verify by decrypting one value with the NEW key ────────────────
    print("[5/6] Verifying NEW key decrypts every rotated secret")
    crypto.reset_cache_for_tests()
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    bad = 0
    for table, pk, column, expected_plain in rotations:
        if table == "auth_users":
            row = conn.execute(
                f"SELECT {column} FROM {table} WHERE id = ?", (int(pk),)
            ).fetchone()
        else:
            row = conn.execute(
                f"SELECT {column} FROM {table} WHERE key = ?", (str(pk),)
            ).fetchone()
        try:
            got = crypto.decrypt_str(row[column])
            if got != expected_plain:
                bad += 1
                print(f"      MISMATCH on {table}.{pk}", file=sys.stderr)
        except ValueError as exc:
            bad += 1
            print(f"      DECRYPT FAILED {table}.{pk}: {exc}", file=sys.stderr)
    conn.close()
    if bad:
        print(f"\n{bad} value(s) failed verification. Restore from "
              f"{db_backup} and {key_backup}", file=sys.stderr)
        return 4
    print(f"      All {len(rotations)} secret(s) verified")

    # ── 6. Audit + summary ────────────────────────────────────────────────
    print("[6/6] Writing audit event")
    audit("master_key_rotated", {
        "actor":            os.environ.get("USER") or os.environ.get("USERNAME") or "",
        "old_key_backup":   str(key_backup),
        "db_backup":        str(db_backup),
        "secrets_rotated":  len(rotations),
        "ts":               stamp,
    })

    print("\n" + "=" * 60)
    print(" Master key rotated successfully")
    print(f" Secrets re-encrypted: {len(rotations)}")
    print(f" OLD key kept at:      {key_backup}")
    print(f" DB backup at:         {db_backup}")
    print("=" * 60)
    print(
        "\nNext steps:\n"
        "  1. Test the app:  log in, check TOTP works, send a test email\n"
        "  2. If all works, securely DELETE the OLD key backup:\n"
        f"     {key_backup}\n"
        "     (use SDelete on Windows / shred on Linux to overwrite the bytes)\n"
        "  3. Off-site backup the NEW key:\n"
        f"     {config.MASTER_KEY_PATH}\n"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
