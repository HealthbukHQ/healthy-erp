#!/usr/bin/env bash
# Apply HealthBuk code changes to the running local stack.
#
# Usage:
#   bash ./healthbuk-refresh.sh            # restart, migrate, clear cache
#   bash ./healthbuk-refresh.sh --fast     # restart and clear cache only
set -euo pipefail
cd "$(dirname "$0")"

FAST=0
case "${1:-}" in
    ""|--migrate) FAST=0 ;;
    --fast) FAST=1 ;;
    -h|--help)
        echo "Usage: bash ./healthbuk-refresh.sh [--fast]"
        echo "  (no options)  Restart app containers, run migrations, clear cache"
        echo "  --fast        Restart app containers and clear cache only"
        exit 0
        ;;
    *)
        echo "Unknown option: $1" >&2
        echo "Usage: bash ./healthbuk-refresh.sh [--fast]" >&2
        exit 1
        ;;
esac

compose() {
    bash ./healthbuk-compose.sh "$@"
}

echo "Restarting app containers..."
# Restart frontend too: nginx caches backend's container IP on startup, and a
# backend restart can hand it a new IP, which shows up as 502 Bad Gateway.
compose restart backend queue-long queue-short scheduler frontend

if [ "$FAST" -eq 0 ]; then
    echo "Running migrations..."
    compose exec -T backend bench --site frontend migrate
fi

echo "Clearing cache..."
compose exec -T backend bench --site frontend clear-cache

echo "Done. Changes are live."
