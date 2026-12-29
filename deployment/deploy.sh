#!/usr/bin/env bash
# Deploy the latest HealthBuk ERP code on a Linux/Docker server.
#
# Usage:
#   bash ./deploy.sh                              # deploy current branch
#   bash ./deploy.sh feat/healthbuk-facility-integration
#   DEPLOY_BRANCH=develop bash ./deploy.sh
#
# Environment overrides:
#   SITE=frontend          Frappe site name
#   HEALTHBUK_PORT=8080    Published HTTP port (also read from .env)
#   DEPLOY_BRANCH=...      Branch to deploy when no argument is passed
#   SKIP_BUILD=1           Skip bench build --app erpnext
#   SKIP_MIGRATE=1         Skip bench migrate
set -euo pipefail

DEPLOY_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_DIR="$(cd "$DEPLOY_DIR/.." && pwd)"
cd "$DEPLOY_DIR"

if [ -f .env ]; then
    set -a
    # shellcheck disable=SC1091
    . ./.env
    set +a
fi

SITE="${SITE:-frontend}"
PORT="${HEALTHBUK_PORT:-8080}"
BRANCH="${1:-${DEPLOY_BRANCH:-}}"

compose() {
    bash ./healthbuk-compose.sh "$@"
}

log() {
    printf '\n==> %s\n' "$*"
}

if ! git -C "$REPO_DIR" rev-parse --is-inside-work-tree >/dev/null 2>&1; then
    echo "Not a git checkout: $REPO_DIR" >&2
    exit 1
fi

if [ -z "$BRANCH" ]; then
    BRANCH="$(git -C "$REPO_DIR" branch --show-current)"
    if [ -z "$BRANCH" ]; then
        echo "Detached HEAD. Pass a branch name or set DEPLOY_BRANCH." >&2
        exit 1
    fi
fi

if [ -n "$(git -C "$REPO_DIR" status --porcelain --untracked-files=no)" ]; then
    echo "Tracked files have uncommitted changes in $REPO_DIR." >&2
    echo "Commit, stash or discard them before deploying." >&2
    git -C "$REPO_DIR" status --short --untracked-files=no >&2
    exit 1
fi

log "Fetching origin/$BRANCH"
git -C "$REPO_DIR" fetch origin "refs/heads/$BRANCH:refs/remotes/origin/$BRANCH"

if git -C "$REPO_DIR" show-ref --verify --quiet "refs/heads/$BRANCH"; then
    git -C "$REPO_DIR" switch "$BRANCH"
else
    git -C "$REPO_DIR" switch -c "$BRANCH" --track "origin/$BRANCH"
fi
git -C "$REPO_DIR" merge --ff-only "origin/$BRANCH"

log "Deployed commit: $(git -C "$REPO_DIR" log -1 --oneline)"

log "Ensuring Docker stack is running"
compose up -d

if [ "${SKIP_MIGRATE:-0}" != "1" ]; then
    log "Running database migrations for $SITE"
    compose exec -T backend bench --site "$SITE" migrate
else
    log "Skipping migrations (SKIP_MIGRATE=1)"
fi

if [ "${SKIP_BUILD:-0}" != "1" ]; then
    log "Building frontend assets"
    compose exec -T backend bash -lc \
        'export PATH=$(ls -d /home/frappe/.nvm/versions/node/*/bin | tail -1):$PATH; bench build --app erpnext'
else
    log "Skipping asset build (SKIP_BUILD=1)"
fi

log "Restarting app containers and clearing cache"
bash ./healthbuk-refresh.sh --fast

if command -v curl >/dev/null 2>&1; then
    log "Waiting for HTTP health check on port $PORT"
    for attempt in $(seq 1 30); do
        if curl -fsS "http://127.0.0.1:$PORT/api/method/ping" >/dev/null 2>&1; then
            echo "Health check OK (attempt $attempt)."
            log "Deployment complete."
            exit 0
        fi
        sleep 2
    done
    echo "Health check failed: http://127.0.0.1:$PORT/api/method/ping" >&2
    echo "Check logs with: bash ./healthbuk-compose.sh logs --tail=100 backend" >&2
    exit 1
fi

log "Deployment complete."
