"""CLI batch runner for the transaction generation pipeline."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from transaction_docs.logging_config import setup_logging
from transaction_docs.service import generate_transaction


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Generate the full dispatch packet from a JSON input file."
    )
    parser.add_argument("--input", required=True, help="Path to JSON input file")
    parser.add_argument(
        "--actor", default="cli",
        help="Operator name recorded in the audit trail.",
    )
    args = parser.parse_args()
    setup_logging()
    with Path(args.input).open("r", encoding="utf-8") as f:
        data = json.load(f)
    result = generate_transaction(data, actor=args.actor)
    print(json.dumps(result["outputs"], indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
