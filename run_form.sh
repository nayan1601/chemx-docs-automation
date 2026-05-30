#!/usr/bin/env bash
set -euo pipefail
source .venv/bin/activate
# Bind to localhost only.  In production Caddy (or another reverse proxy)
# terminates TLS and forwards to 127.0.0.1:8501.  Binding to 0.0.0.0 would
# bypass Caddy entirely and expose Streamlit's plaintext HTTP on every
# interface — including over the LAN — which defeats the zero-trust posture.
streamlit run streamlit_input_form.py --server.address 127.0.0.1 --server.port 8501
