#!/usr/bin/env bash
# Backup the CashBuk site (database + files) and copy it to ./backups.
# Linux equivalent of cashbuk-backup.ps1 - use in cron, e.g.:
#   0 2 * * * cd /opt/cashbuk/healthy-erp/deployment && ./cashbuk-backup.sh >> backup.log 2>&1
set -euo pipefail
cd "$(dirname "$0")"

./cashbuk-compose.sh exec -T backend bench --site frontend backup --with-files

mkdir -p backups
cid=$(./cashbuk-compose.sh ps -q backend)
docker cp "$cid:/home/frappe/frappe-bench/sites/frontend/private/backups/." backups

echo "Backup copied to $(pwd)/backups"
ls -lt backups | head -n 6
