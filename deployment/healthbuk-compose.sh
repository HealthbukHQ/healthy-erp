#!/usr/bin/env bash
# Linux wrapper: runs docker compose with pwd.yml (frappe_docker) + compose.local.yml (here).
# Usage: ./healthbuk-compose.sh up -d
set -euo pipefail
cd "$(dirname "$0")"
DEPLOY=$(pwd)

if [ -f .env ]; then
    set -a
    # shellcheck disable=SC1091
    . ./.env
    set +a
fi

FRAPPE_DOCKER="${FRAPPE_DOCKER_DIR:-$(cd ../.. && pwd)/frappe_docker}"
if [ ! -f "$FRAPPE_DOCKER/pwd.yml" ]; then
    echo "frappe_docker not found at $FRAPPE_DOCKER. Run ./setup.sh first." >&2
    exit 1
fi

exec docker compose --project-directory "$FRAPPE_DOCKER" --env-file "$DEPLOY/.env" \
    -f "$FRAPPE_DOCKER/pwd.yml" -f "$DEPLOY/compose.local.yml" \
    -f "$FRAPPE_DOCKER/overrides/compose.postgres.yaml" \
    -f "$DEPLOY/compose.postgres.yml" "$@"
