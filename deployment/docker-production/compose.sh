#!/usr/bin/env bash
# Runs docker compose for the production stack with every file in the right order.
# Usage: bash deployment/docker-production/compose.sh up -d
set -euo pipefail

HERE=$(cd "$(dirname "$0")" && pwd)
REPO=$(cd "$HERE/../.." && pwd)
FRAPPE_DOCKER="${FRAPPE_DOCKER_DIR:-$(dirname "$REPO")/frappe_docker}"

if [ ! -f "$FRAPPE_DOCKER/compose.yaml" ]; then
    echo "frappe_docker not found at $FRAPPE_DOCKER. See deployment/docker-production/README.md, section 2." >&2
    exit 1
fi
if [ ! -f "$FRAPPE_DOCKER/.env" ]; then
    echo "Missing $FRAPPE_DOCKER/.env. See deployment/docker-production/README.md, section 5." >&2
    exit 1
fi

cd "$FRAPPE_DOCKER"
exec docker compose \
    -f compose.yaml \
    -f overrides/compose.redis.yaml \
    -f overrides/compose.postgres.yaml \
    -f overrides/compose.proxy.yaml \
    -f overrides/compose.https.yaml \
    -f "$REPO/deployment/compose.postgres.yml" \
    -f "$HERE/compose.prod.yml" \
    --env-file .env "$@"
