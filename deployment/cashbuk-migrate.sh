#!/usr/bin/env bash
# Run database migrations for the local CashBuk/ERPNext site.
set -euo pipefail
cd "$(dirname "$0")"

SITE="${SITE:-frontend}"
./cashbuk-compose.sh exec -T backend bench --site "$SITE" migrate
./cashbuk-compose.sh exec -T backend bench --site "$SITE" clear-cache
echo "Migration finished for site: $SITE"
