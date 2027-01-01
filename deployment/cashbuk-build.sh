#!/usr/bin/env bash
# Rebuild frontend assets for the local CashBuk/ERPNext app.
set -euo pipefail
cd "$(dirname "$0")"

SITE="${SITE:-frontend}"
./cashbuk-compose.sh exec -T backend bash -lc 'export PATH=$(ls -d /home/frappe/.nvm/versions/node/*/bin | tail -1):$PATH; bench build --app erpnext'
./cashbuk-compose.sh exec -T backend bench --site "$SITE" clear-cache
echo "Build finished. Hard-refresh the browser (Ctrl+Shift+R)."
