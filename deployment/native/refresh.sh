#!/usr/bin/env bash
# Restart native HealthBuk services and clear cache without pulling code.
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

export PATH="$HOME/.local/bin:/usr/local/bin:$PATH"
export FRAPPE_BENCH_PATH="$BENCH_PATH"
export FRAPPE_BENCH_ROOT="$BENCH_PATH"
cd "$BENCH_PATH"

echo "Clearing cache..."
bench --site "$SITE_NAME" clear-cache

echo "Restarting supervisor services..."
sudo -n supervisorctl restart all
sudo -n systemctl reload nginx

echo "Done. Changes are live."
