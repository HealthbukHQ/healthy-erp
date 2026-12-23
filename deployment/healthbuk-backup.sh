#!/usr/bin/env bash
# Backup the HealthBuk site (database + files) and copy it to ./backups.
# Linux equivalent of healthbuk-backup.ps1 - use in cron, e.g.:
#   0 2 * * * cd /opt/healthbuk/healthy-erp/deployment && ./healthbuk-backup.sh >> backup.log 2>&1
set -euo pipefail
cd "$(dirname "$0")"

./healthbuk-compose.sh exec -T backend bench --site frontend backup --with-files

mkdir -p backups
cid=$(./healthbuk-compose.sh ps -q backend)
docker cp "$cid:/home/frappe/frappe-bench/sites/frontend/private/backups/." backups

echo "Backup copied to $(pwd)/backups"
ls -lt backups | head -n 6
