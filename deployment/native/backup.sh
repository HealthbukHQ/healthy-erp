#!/usr/bin/env bash
# Backup the native HealthBuk site (database + files) and copy backups to $BENCH_PATH/backups.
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
cd "$BENCH_PATH"

bench --site "$SITE_NAME" backup --with-files

mkdir -p "$BENCH_PATH/backups"
cp -a "$BENCH_PATH/sites/$SITE_NAME/private/backups/." "$BENCH_PATH/backups/"

echo "Backup copied to $BENCH_PATH/backups"
ls -lt "$BENCH_PATH/backups" | head -n 6
