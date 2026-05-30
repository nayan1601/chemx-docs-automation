#!/usr/bin/env python3
"""Create or reset a ChemX login user (interactive + scripted-safe).

V9 uses encrypted TOTP secrets at rest — the master key is ensured by
:func:`transaction_docs.crypto.ensure_master_key` on first call.

Typical interactive run::

    python setup_auth_user.py --username admin \\
        --full-name "Administrator" --role admin

The script prompts twice for the password via :func:`getpass.getpass`,
hashes it with bcrypt, generates a 160-bit TOTP secret, encrypts and stores
it, then writes the QR PNG and a sealed provisioning text file under
``secrets/`` with mode 0600.

Scripted (CI) runs may pass ``--password`` explicitly; a warning is printed
reminding the operator to clear shell history afterwards.
"""

from __future__ import annotations

import argparse
import getpass
import os
import sys
from pathlib import Path

import qrcode

from transaction_docs import database as db
from transaction_docs.auth import MIN_PASSWORD_LEN, create_user
from transaction_docs.config import SECRETS_DIR
from transaction_docs.crypto import ensure_master_key
from transaction_docs.logging_config import setup_logging

CHMOD_DIR = 0o700
CHMOD_FILE = 0o600


def _ensure_secrets_dir() -> Path:
    SECRETS_DIR.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(SECRETS_DIR, CHMOD_DIR)
    except (OSError, NotImplementedError):
        pass
    return SECRETS_DIR


def _prompt_password() -> str:
    while True:
        pw1 = getpass.getpass("Password: ")
        if len(pw1) < MIN_PASSWORD_LEN:
            print(
                f"Password must be at least {MIN_PASSWORD_LEN} characters. "
                "Try again.",
                file=sys.stderr,
            )
            continue
        pw2 = getpass.getpass("Confirm password: ")
        if pw1 != pw2:
            print("Passwords don't match — try again.", file=sys.stderr)
            continue
        return pw1


def _write_secret_files(
    username: str, totp_secret: str, provisioning_uri: str
) -> tuple[Path, Path]:
    secrets_dir = _ensure_secrets_dir()
    safe_user = username.replace("@", "_").replace(".", "_")
    qr_path = secrets_dir / f"auth_qr_{safe_user}.png"
    txt_path = secrets_dir / f"auth_secret_{safe_user}.txt"

    img = qrcode.make(provisioning_uri)
    img.save(qr_path)
    txt_path.write_text(
        (
            f"# ChemX Authenticator provisioning for user: {username}\n"
            f"# Scan the QR image at: {qr_path}\n"
            f"# Or enter this secret manually in Authy/Google/Microsoft "
            f"Authenticator:\n"
            f"\nTOTP_SECRET={totp_secret}\n"
            f"\n# After adding the account in your authenticator app, "
            f"DELETE THIS FILE.\n"
        ),
        encoding="utf-8",
    )
    for p in (qr_path, txt_path):
        try:
            os.chmod(p, CHMOD_FILE)
        except (OSError, NotImplementedError):
            pass
    return qr_path, txt_path


def main() -> None:
    parser = argparse.ArgumentParser(
        description=(
            "Create or reset an app login user with Authenticator-compatible "
            "TOTP 2FA."
        )
    )
    parser.add_argument("--username", required=True, help="Login username")
    parser.add_argument(
        "--password",
        default=None,
        help=(
            "Password. Omit to be prompted (recommended). Passing on the "
            "command line leaks the password into shell history."
        ),
    )
    parser.add_argument("--full-name", default="", help="Display name")
    parser.add_argument(
        "--email", default=None,
        help="Optional email (used in audit logs and future password reset).",
    )
    parser.add_argument(
        "--role", default="admin",
        choices=["admin", "operator", "viewer"], help="User role",
    )
    parser.add_argument(
        "--force-change",
        action="store_true",
        help=(
            "Mark the password as temporary; the user will be required to "
            "change it on first sign-in."
        ),
    )
    parser.add_argument(
        "--show-secret",
        action="store_true",
        help=(
            "Print the TOTP secret to stdout (off by default to keep it "
            "out of operations chat logs and terminal scrollback)."
        ),
    )
    args = parser.parse_args()

    setup_logging()
    db.init_db()
    ensure_master_key()

    if args.password is None:
        password = _prompt_password()
    else:
        password = args.password
        print(
            "WARNING: --password was supplied on the command line. Clear "
            "your shell history (e.g. `history -c`) after this run.",
            file=sys.stderr,
        )

    user = create_user(
        username=args.username,
        password=password,
        full_name=args.full_name or args.username,
        email=args.email,
        role=args.role,
        is_active=True,
        must_change_password=bool(args.force_change),
    )

    qr_path, txt_path = _write_secret_files(
        user["username"], user["totp_secret"], user["provisioning_uri"]
    )

    print("\nAUTH USER CREATED / UPDATED")
    print("---------------------------")
    print("Username:", user["username"])
    print("Role:    ", user["role"])
    print("Force-change-on-first-login:", "YES" if args.force_change else "NO")
    print("QR image:", qr_path.resolve())
    print("Secret:  ", txt_path.resolve())
    if args.show_secret:
        print("TOTP secret:", user["totp_secret"])
    print(
        "\nScan the QR image in Authy / Google Authenticator / Microsoft "
        "Authenticator.\n"
        "DELETE both files in secrets/ once the account is added in the "
        "app.\n"
    )


if __name__ == "__main__":
    main()
