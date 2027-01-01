#!/usr/bin/env bash
# Deploy CashBuk ERP on a Docker production host (frappe_docker stack).
#
# Usage:
#   bash deployment/docker-production/deploy.sh             # deploy main-app
#   bash deployment/docker-production/deploy.sh main-app
#
# Environment overrides:
#   DEPLOY_BRANCH=main-app
#   FRAPPE_DOCKER_DIR=/opt/cashbuk/frappe_docker
#   FRAPPE_BRANCH=version-17
#   FRAPPE_PATH=https://github.com/frappe/frappe
#
# Steps: update the checkout (ff-only), build an image tagged with the commit,
# start the stack on that image, migrate and clear cache on every site.
set -euo pipefail

HERE=$(cd "$(dirname "$0")" && pwd)
REPO=$(cd "$HERE/../.." && pwd)
FRAPPE_DOCKER="${FRAPPE_DOCKER_DIR:-$(dirname "$REPO")/frappe_docker}"
BRANCH="${1:-${DEPLOY_BRANCH:-main-app}}"
FRAPPE_BRANCH="${FRAPPE_BRANCH:-version-17}"
FRAPPE_PATH="${FRAPPE_PATH:-https://github.com/frappe/frappe}"

log() { echo "==> $*"; }
compose() { bash "$HERE/compose.sh" "$@"; }

case "$BRANCH" in
    *[!A-Za-z0-9._/-]*|'') echo "Invalid branch: $BRANCH" >&2; exit 1 ;;
esac

if [ ! -f "$FRAPPE_DOCKER/.env" ]; then
    echo "Missing $FRAPPE_DOCKER/.env. See deployment/docker-production/README.md, section 5." >&2
    exit 1
fi

set_env() {
    local key="$1" value="$2" file="$FRAPPE_DOCKER/.env"
    if grep -q "^${key}=" "$file"; then
        sed -i "s|^${key}=.*|${key}=${value}|" "$file"
    else
        echo "${key}=${value}" >> "$file"
    fi
}

cd "$REPO"

if [ -n "$(git status --porcelain --untracked-files=no)" ]; then
    echo "Tracked local changes in $REPO. Refusing to deploy." >&2
    exit 1
fi

log "Updating $REPO to origin/$BRANCH"
git fetch --prune origin "$BRANCH"
if ! git show-ref --verify --quiet "refs/heads/$BRANCH"; then
    git branch --track "$BRANCH" "origin/$BRANCH"
fi
git switch "$BRANCH"
git merge --ff-only "origin/$BRANCH"

COMMIT=$(git rev-parse HEAD)
TAG=$(git rev-parse --short=12 HEAD)
REMOTE_URL=$(git remote get-url origin)

REMOTE_HEAD=$(git ls-remote origin "refs/heads/$BRANCH" | cut -f1)
if [ "$REMOTE_HEAD" != "$COMMIT" ]; then
    echo "origin/$BRANCH moved during deploy ($COMMIT vs $REMOTE_HEAD). Re-run." >&2
    exit 1
fi

case "$REMOTE_URL" in
    *://*@*) echo "origin URL contains credentials. Use a credential helper instead." >&2; exit 1 ;;
esac

IMAGE=$(sed -n 's/^CASHBUK_IMAGE=//p' "$FRAPPE_DOCKER/.env" | tail -n 1)
IMAGE=${IMAGE:-cashbuk/erp}
set_env CASHBUK_IMAGE "$IMAGE"

APPS_JSON=$(printf '[{"url":"%s","branch":"%s"}]' "$REMOTE_URL" "$BRANCH")
APPS_B64=$(printf '%s' "$APPS_JSON" | base64 -w0)

log "Building $IMAGE:$TAG from $BRANCH ($COMMIT)"
(
    cd "$FRAPPE_DOCKER"
    docker build \
        --build-arg=FRAPPE_PATH="$FRAPPE_PATH" \
        --build-arg=FRAPPE_BRANCH="$FRAPPE_BRANCH" \
        --build-arg=APPS_JSON_BASE64="$APPS_B64" \
        --tag "$IMAGE:$TAG" \
        --file images/layered/Containerfile .
)

set_env CASHBUK_TAG "$TAG"

log "Starting stack on $IMAGE:$TAG"
compose up -d

log "Waiting for backend"
ready=0
for _ in $(seq 1 30); do
    if compose exec -T backend python -c \
        "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/method/ping', timeout=5)" \
        >/dev/null 2>&1; then
        ready=1
        break
    fi
    sleep 5
done
if [ "$ready" -ne 1 ]; then
    echo "Backend did not answer on port 8000. Check: bash deployment/docker-production/compose.sh logs backend" >&2
    exit 1
fi

SITES=$(compose exec -T backend bash -c \
    'for d in sites/*/; do [ -f "$d/site_config.json" ] && basename "$d"; done' | tr -d '\r')
if [ -z "$SITES" ]; then
    echo "No sites found in the backend container." >&2
    exit 1
fi

# Run every site even if one fails, then report all failures together.
FAILED=()
while IFS= read -r site; do
    log "Migrating $site"
    if ! compose exec -T backend bench --site "$site" migrate; then
        FAILED+=("$site (migrate)")
        continue
    fi
    log "Clearing cache for $site"
    if ! compose exec -T backend bench --site "$site" clear-cache; then
        FAILED+=("$site (clear-cache)")
    fi
done <<< "$SITES"

if [ "${#FAILED[@]}" -gt 0 ]; then
    echo "Deploy finished with failures:" >&2
    printf '  %s\n' "${FAILED[@]}" >&2
    exit 1
fi

log "Deployed $IMAGE:$TAG ($BRANCH) to all sites"
