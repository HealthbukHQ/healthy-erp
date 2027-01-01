#!/usr/bin/env bash
set -euo pipefail

# Usage:
#   ./scripts/refresh-cashbuk-docker.sh [site] [app]
#   COMPOSE_DIR=/path/to/frappe_docker ./scripts/refresh-cashbuk-docker.sh [site] [app]
#
# Defaults: site=frontend app=erpnext
# Run this from your frappe_docker compose directory, or set COMPOSE_DIR.

COMPOSE_DIR="${COMPOSE_DIR:-$(pwd)}"
SITE="${1:-frontend}"
APP="${2:-erpnext}"
SERVICES=(backend frontend websocket scheduler queue-short queue-long)

cd "$COMPOSE_DIR"

echo "==> Building assets for $APP"
docker compose exec -T backend bench build --app "$APP"

echo "==> Clearing cache for site: $SITE"
docker compose exec -T backend bench --site "$SITE" clear-cache

echo "==> Restarting services: ${SERVICES[*]}"
docker compose restart "${SERVICES[@]}"

echo "==> Done"
