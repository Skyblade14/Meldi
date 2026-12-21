#!/usr/bin/env bash
# Meldi lokal starten (Linux, Entwicklung/Test), nur HTTP auf http://localhost:8000.
# Mikrofon geht im Browser nur ueber localhost oder HTTPS. Fuer den Handytest im WLAN siehe deploy/start-lan-test.sh.
set -euo pipefail
root="$(cd "$(dirname "$0")/.." && pwd)"

(cd "$root/frontend" && { [ -d node_modules ] || npm ci; } && npm run build)
(cd "$root/backend" && uv sync && uv run meldi demo)

echo
(cd "$root/backend" && uv run meldi zugang --adresse "http://localhost:8000")  # Links mit Zugangscode
echo
cd "$root/backend" && MELDI_COOKIE_SECURE=false uv run uvicorn --factory app.main:create_app --host 127.0.0.1 --port 8000
