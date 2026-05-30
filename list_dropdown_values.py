"""Dump the live dropdown values (parties, vehicles, transporters, POs) as JSON.

Useful for debugging or for exporting the current master data.
V9 doesn't seed any data; this just reads what's in the DB.
"""

import json

from transaction_docs.database import dropdown_values, init_db
from transaction_docs.logging_config import setup_logging

if __name__ == "__main__":
    setup_logging()
    init_db(seed=False)
    print(json.dumps(dropdown_values(), indent=2, ensure_ascii=False, default=str))
