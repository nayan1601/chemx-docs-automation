"""Wipe and re-initialise the SQLite database (V9, fresh-deploy mode).

In V9 the master.key Fernet secret is also deleted so the new database
starts with a fresh key — never with a stale key tied to old (but
deleted) TOTP secrets.  After running this, you MUST re-create every
auth user.

Use cases:
- Local development reset.
- Throwing away a CI scratch database.
- NEVER use this on a production server with real users.
"""

from transaction_docs.config import DB_PATH, MASTER_KEY_PATH
from transaction_docs.crypto import ensure_master_key, reset_cache_for_tests
from transaction_docs.database import init_db
from transaction_docs.logging_config import setup_logging

if __name__ == "__main__":
    setup_logging()
    if DB_PATH.exists():
        DB_PATH.unlink()
        print(f"Deleted {DB_PATH}")
    if MASTER_KEY_PATH.exists():
        MASTER_KEY_PATH.unlink()
        print(f"Deleted {MASTER_KEY_PATH}")
    reset_cache_for_tests()
    init_db(seed=False)
    ensure_master_key()
    print("Fresh database + master key created.")
    print("Re-create users with: python setup_auth_user.py --username ...")
