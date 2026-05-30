"""One-shot DB initializer.

V9 starts the database genuinely empty.  Add operators via
``setup_auth_user.py`` and add master data via the Streamlit Master tab.
"""

from transaction_docs.database import init_db
from transaction_docs.logging_config import setup_logging
from transaction_docs.crypto import ensure_master_key

if __name__ == "__main__":
    setup_logging()
    init_db(seed=False)
    ensure_master_key()
    print("Database initialized. No seed data inserted (fresh-deployment mode).")
    print("Next steps:")
    print("  1. Create the first admin user:")
    print("     python setup_auth_user.py --username admin "
          "--full-name 'Administrator' --role admin --force-change")
    print("  2. Start the form: ./run_form.sh   (or run_form_windows.ps1)")
