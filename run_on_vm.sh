#!/usr/bin/env bash
# Run from the project directory on the existing VM behind an HTTPS reverse proxy.
set -euo pipefail
cd -- "$(dirname -- "$0")"
python3 -m venv venv
venv/bin/python -m pip install -r requirements.txt
# One server owns discovery, command polling and the durable application queue.
# Supply AUTOAPPLY_ACCESS_TOKEN through the environment/.env. Never expose the
# raw HTTP listener publicly: terminate HTTPS at the existing reverse proxy.
exec venv/bin/python -m uvicorn main:app --host 127.0.0.1 --port 8080
