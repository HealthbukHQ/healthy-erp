#!/usr/bin/env bash
# Deploy the latest HealthBuk ERP code on a native (non-Docker) bench server.
#
# Usage:
#   bash ./deploy.sh                    # deploy current branch
#   bash ./deploy.sh main               # deploy a specific branch
#   DEPLOY_BRANCH=main bash ./deploy.sh
#
# Environment overrides:
#   BENCH_PATH=/opt/healthbuk/frappe-bench
#   APP_PATH=...             defaults to $BENCH_PATH/apps/erpnext
#   SITE_NAME=frontend
#   NATIVE_HTTP_PORT=80
#   SKIP_DEPS=1
#   SKIP_BUILD=1
#   SKIP_MIGRATE=1
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
APP_PATH="${APP_PATH:-$(cd "$SCRIPT_DIR/../.." && pwd)}"
ENV_FILE="${ENV_FILE:-$HOME/.healthbuk-native.env}"

if [ -f "$ENV_FILE" ]; then
    set -a
    # shellcheck disable=SC1090
    . "$ENV_FILE"
    set +a
fi

BENCH_PATH="${BENCH_PATH:-/opt/healthbuk/frappe-bench}"
SITE_NAME="${SITE_NAME:-frontend}"
PORT="${NATIVE_HTTP_PORT:-80}"
BRANCH="${1:-${DEPLOY_BRANCH:-}}"

export PATH="$HOME/.local/bin:/usr/local/bin:$PATH"
export FRAPPE_BENCH_PATH="$BENCH_PATH"
export FRAPPE_BENCH_ROOT="$BENCH_PATH"

log() {
    printf '\n==> %s\n' "$*"
}

restart_services() {
    log "Restarting application services"
    sudo -n supervisorctl restart all
    sudo -n systemctl reload nginx
}

if [ -z "$BRANCH" ]; then
    BRANCH="$(git -C "$APP_PATH" branch --show-current)"
    if [ -z "$BRANCH" ]; then
        echo "Detached HEAD. Pass a branch name or set DEPLOY_BRANCH." >&2
        exit 1
    fi
fi

if [ -n "$(git -C "$APP_PATH" status --porcelain --untracked-files=no)" ]; then
    echo "Tracked files have uncommitted changes in $APP_PATH." >&2
    echo "Commit, stash or discard them before deploying." >&2
    git -C "$APP_PATH" status --short --untracked-files=no >&2
    exit 1
fi

log "Fetching origin/$BRANCH"
git -C "$APP_PATH" fetch origin "refs/heads/$BRANCH:refs/remotes/origin/$BRANCH"

if git -C "$APP_PATH" show-ref --verify --quiet "refs/heads/$BRANCH"; then
    git -C "$APP_PATH" switch "$BRANCH"
else
    git -C "$APP_PATH" switch -c "$BRANCH" --track "origin/$BRANCH"
fi
git -C "$APP_PATH" merge --ff-only "origin/$BRANCH"

log "Deployed commit: $(git -C "$APP_PATH" log -1 --oneline)"

cd "$BENCH_PATH"

# erpnext's islands package links to ../../frappe/ui. Keep frappe available
# as a sibling of an external app checkout.
FRAPPE_SIBLING="$(dirname "$APP_PATH")/frappe"
if [ ! -d "$FRAPPE_SIBLING" ]; then
    ln -sfn "$BENCH_PATH/apps/frappe" "$FRAPPE_SIBLING"
fi

if [ "${SKIP_DEPS:-0}" != "1" ]; then
    log "Installing Python and Node dependencies"
    if command -v uv >/dev/null 2>&1; then
        uv pip install --python "$BENCH_PATH/env/bin/python" -e "$APP_PATH"
    else
        "$BENCH_PATH/env/bin/python" -m pip install -e "$APP_PATH"
    fi
    (cd "$APP_PATH" && yarn install --frozen-lockfile --production=false --ignore-scripts)
    (cd "$APP_PATH/banking" && yarn install --frozen-lockfile --production=false)
    (cd "$APP_PATH/islands" && yarn install --frozen-lockfile --production=false)
else
    log "Skipping dependency install (SKIP_DEPS=1)"
fi

if [ "${SKIP_MIGRATE:-0}" != "1" ]; then
    log "Running database migrations for $SITE_NAME"
    bench --site "$SITE_NAME" migrate
else
    log "Skipping migrations (SKIP_MIGRATE=1)"
fi

if [ "${SKIP_BUILD:-0}" != "1" ]; then
    log "Building frontend assets"
    bench build --app erpnext
else
    log "Skipping asset build (SKIP_BUILD=1)"
fi

log "Clearing cache"
bench --site "$SITE_NAME" clear-cache
restart_services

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
    echo "Check logs with: sudo supervisorctl status && sudo tail -n 100 /var/log/nginx/error.log" >&2
    exit 1
fi

log "Deployment complete."
