#!/usr/bin/env bash
# Run the CLI sample transaction through V9.
# Output PDFs land in output/ and an audit event is written under the
# actor name "cli-sample".
set -euo pipefail
source .venv/bin/activate
python generate_transaction_docs.py \
    --input sample_inputs/full_transaction_input.json \
    --actor cli-sample
