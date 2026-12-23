#!/usr/bin/env bash
# Linux setup: creates .env, clones frappe_docker if missing, starts the stack.
set -euo pipefail
cd "$(dirname "$0")"
DEPLOY=$(pwd)

FRAPPE_DOCKER="${FRAPPE_DOCKER_DIR:-$(cd ../.. && pwd)/frappe_docker}"
if [ ! -f "$FRAPPE_DOCKER/pwd.yml" ]; then
    echo "frappe_docker not found at $FRAPPE_DOCKER - cloning upstream..."
    mkdir -p "$(dirname "$FRAPPE_DOCKER")"
    git clone --depth 1 https://github.com/frappe/frappe_docker.git "$FRAPPE_DOCKER"
fi

if [ ! -f .env ]; then
    cp .env.example .env
    APP_PATH=$(cd .. && pwd)
    sed -i "s|^HEALTHBUK_APP_PATH=.*|HEALTHBUK_APP_PATH=$APP_PATH|" .env
    sed -i "s|^FRAPPE_DOCKER_DIR=.*|FRAPPE_DOCKER_DIR=$FRAPPE_DOCKER|" .env 2>/dev/null || true
    grep -q '^FRAPPE_DOCKER_DIR=' .env || echo "FRAPPE_DOCKER_DIR=$FRAPPE_DOCKER" >> .env
    echo "Created $DEPLOY/.env"
fi

exec ./healthbuk-compose.sh up -d
