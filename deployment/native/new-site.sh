#!/usr/bin/env bash
# Create a new client site on the native (non-Docker) CashBuk ERP bench.
#
# Usage:
#   bash ./new-site.sh <fqdn> [admin-password]
#   ADMIN_PASSWORD='...' bash ./new-site.sh client1.cb.healthbuk.com
#
# <fqdn> may be a bare hostname or a full URL (https://client1.cb.healthbuk.com/).
# The site name is always the hostname (DNS multitenancy routes by Host header).
#
# Environment:
#   ENV_FILE=...               explicit env file to load (default: first found of
#                              ~/.cashbuk-native.env, deployment/.env, repo/.env)
#   BENCH_PATH=...             bench directory (default from env; else FRAPPE_BENCH_PATH)
#   DB_ROOT_USERNAME=postgres  Postgres superuser used to create the site DB
#   DB_ROOT_PASSWORD=...       Postgres superuser password (required for creation)
#   ADMIN_PASSWORD=...         Administrator password (arg wins; default As123456789#)
#   SITE_APP=erpnext           app to install on the new site
#   SKIP_BUILD=1               skip `bench build`
#   SKIP_SSL=1                 skip certificate setup
#   SKIP_RESTART=1             skip supervisor restart
#   SSL_INTERACTIVE=1          run `bench setup lets-encrypt` interactively
#                              (default is non-interactive `-n`)
#   WILDCARD_CERT_NAME=...     certbot certificate name that covers this site
#                              (used to wire an existing wildcard cert to nginx)
#
# Idempotent: skips site creation if the site already exists, skips certificate
# issuance if a covering certificate already exists, and skips optional steps
# when their required tools are not installed.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_DIR="$(cd "$SCRIPT_DIR/../.." && pwd)"

log() {
    printf '\n==> %s\n' "$*"
}

warn() {
    printf 'WARNING: %s\n' "$*" >&2
}

die() {
    printf 'ERROR: %s\n' "$*" >&2
    exit 1
}

# --- load env files (bench path, DB creds, etc.) ------------------------------
ENV_FILES=()
[ -n "${ENV_FILE:-}" ] && ENV_FILES+=("$ENV_FILE")
ENV_FILES+=("$HOME/.cashbuk-native.env" "$REPO_DIR/deployment/.env" "$REPO_DIR/.env")

for f in "${ENV_FILES[@]}"; do
    if [ -n "$f" ] && [ -f "$f" ]; then
        set -a
        # shellcheck disable=SC1090
        . "$f"
        set +a
    fi
done

# --- arguments ---------------------------------------------------------------
RAW_TARGET="${1:-}"
if [ -z "$RAW_TARGET" ]; then
    echo "Usage: bash ./new-site.sh <fqdn> [admin-password]" >&2
    exit 1
fi

# Accept a full URL or a bare hostname; keep only the hostname.
SITE="$RAW_TARGET"
SITE="${SITE#http://}"
SITE="${SITE#https://}"
SITE="${SITE%%/*}"
SITE="${SITE%.}"
SITE="$(printf '%s' "$SITE" | tr '[:upper:]' '[:lower:]')"

ADMIN_PASSWORD="${2:-${ADMIN_PASSWORD:-}}"
if [ -z "$ADMIN_PASSWORD" ]; then
    ADMIN_PASSWORD='As123456789#'
fi

SITE_APP="${SITE_APP:-erpnext}"
DB_ROOT_USERNAME="${DB_ROOT_USERNAME:-postgres}"

# --- validate hostname -------------------------------------------------------
if ! printf '%s' "$SITE" | grep -Eq '^[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+$'; then
    die "Invalid hostname: '$RAW_TARGET' (expected e.g. client1.cb.healthbuk.com)"
fi

# --- resolve bench path ------------------------------------------------------
BENCH_PATH="${BENCH_PATH:-${FRAPPE_BENCH_PATH:-${FRAPPE_BENCH_ROOT:-}}}"
BENCH_PATH="${BENCH_PATH%/}"
[ -n "$BENCH_PATH" ] || die "Bench path not found. Set BENCH_PATH (or FRAPPE_BENCH_PATH) in an env file."
[ -d "$BENCH_PATH" ] || die "Bench directory does not exist: $BENCH_PATH"
[ -d "$BENCH_PATH/apps" ] || die "Not a bench directory (no apps/): $BENCH_PATH"

BENCH_BIN="${BENCH_BIN:-$(command -v bench 2>/dev/null || true)}"
if [ -z "$BENCH_BIN" ] && [ -x "$HOME/.local/bin/bench" ]; then
    BENCH_BIN="$HOME/.local/bin/bench"
fi
if [ -z "$BENCH_BIN" ]; then
    if [ -x "$BENCH_PATH/env/bin/bench" ]; then
        BENCH_BIN="$BENCH_PATH/env/bin/bench"
    else
        die "bench CLI not found on PATH."
    fi
fi

PYTHON_BIN="$BENCH_PATH/env/bin/python"
[ -x "$PYTHON_BIN" ] || die "Bench python not found: $PYTHON_BIN"

cd "$BENCH_PATH"

setup_nginx_yes() {
    "$BENCH_BIN" setup nginx --yes --logging combined --log_format combined

    # Production nginx must point at the generated bench config; otherwise a stale
    # copy in /etc/nginx/conf.d silently ignores newly created sites.
    local target="/etc/nginx/conf.d/frappe-bench.conf"
    local generated="$BENCH_PATH/config/nginx.conf"
    if [ ! -L "$target" ] || [ "$(sudo readlink -f "$target" 2>/dev/null || true)" != "$(readlink -f "$generated")" ]; then
        log "Linking $target -> $generated"
        sudo ln -sfn "$generated" "$target"
    fi
}

log "Bench: $BENCH_PATH"
log "Site:  $SITE"

# --- multitenancy must be enabled -------------------------------------------
COMMON_CONFIG="$BENCH_PATH/sites/common_site_config.json"
[ -f "$COMMON_CONFIG" ] || die "Missing $COMMON_CONFIG"

MULTITENANT="$("$PYTHON_BIN" - "$COMMON_CONFIG" <<'PY'
import json, sys
cfg = json.load(open(sys.argv[1]))
val = cfg.get("dns_multitenant", 0)
print("1" if val in (1, True, "1", "true", "True") else "0")
PY
)"

if [ "$MULTITENANT" != "1" ]; then
    die "DNS multitenancy is OFF in $COMMON_CONFIG. Enable it first: bench config dns_multitenant on"
fi

# --- preflight: app and DB credentials ---------------------------------------
if [ ! -d "$BENCH_PATH/apps/$SITE_APP" ]; then
    die "App '$SITE_APP' is not present in $BENCH_PATH/apps. Install it before creating sites."
fi

if [ -z "${DB_ROOT_PASSWORD:-}" ]; then
    DB_ROOT_PASSWORD="$("$PYTHON_BIN" - "$COMMON_CONFIG" <<'PY' 2>/dev/null || true
import json, sys
print(json.load(open(sys.argv[1])).get("root_password", ""))
PY
)"
fi

# --- show summary ------------------------------------------------------------
SITE_EXISTS=0
if [ -f "$BENCH_PATH/sites/$SITE/site_config.json" ]; then
    SITE_EXISTS=1
fi

if [ "$SITE_EXISTS" = "1" ]; then
    log "Site $SITE already exists; skipping site creation"
else
    [ -n "${DB_ROOT_PASSWORD:-}" ] || die "DB_ROOT_PASSWORD is not set. Cannot create site database."
fi

# --- create the site ---------------------------------------------------------
if [ "$SITE_EXISTS" = "0" ]; then
    # Verify Postgres is reachable with the provided credentials, if psql exists.
    if command -v psql >/dev/null 2>&1; then
        if ! PGPASSWORD="$DB_ROOT_PASSWORD" psql -h 127.0.0.1 -U "$DB_ROOT_USERNAME" -d postgres \
            -tAc "select 1" >/dev/null 2>&1; then
            die "Cannot connect to PostgreSQL as '$DB_ROOT_USERNAME' on 127.0.0.1. Check DB_ROOT_PASSWORD / pg_hba."
        fi
    else
        warn "psql not found; skipping Postgres connectivity check"
    fi

    log "Creating site $SITE (Postgres, installing $SITE_APP)"
    "$BENCH_BIN" new-site "$SITE" \
        --db-type postgres \
        --db-root-username "$DB_ROOT_USERNAME" \
        --db-root-password "$DB_ROOT_PASSWORD" \
        --admin-password "$ADMIN_PASSWORD" \
        --install-app "$SITE_APP"
else
    log "Skipping site creation"
fi

# --- build assets ------------------------------------------------------------
if [ "${SKIP_BUILD:-0}" != "1" ]; then
    log "Building assets"
    "$BENCH_BIN" build
else
    log "Skipping asset build (SKIP_BUILD=1)"
fi

# --- nginx configuration -----------------------------------------------------
log "Updating nginx configuration"
setup_nginx_yes
if command -v nginx >/dev/null 2>&1; then
    sudo nginx -t
    sudo systemctl reload nginx
else
    warn "nginx not found; skipping nginx test/reload"
fi

# --- SSL certificate ---------------------------------------------------------
cert_covers_site() {
    local domain="$1"
    local wildcard="*.${domain#*.}"
    local names
    names="$(sudo certbot certificates 2>/dev/null | awk '
        /Certificate Name:/ {name=$3}
        /Domains:/ {for (i=2;i<=NF;i++) {gsub(/[,\r]/,"",$i); if ($i!="") print name " " $i}}
    ' || true)"

    while read -r cname d; do
        [ -n "${d:-}" ] || continue
        if [ "$d" = "$domain" ]; then
            printf '%s\n' "$cname"
            return 0
        fi
    done <<< "$names"

    if [ "${domain#*.}" != "$domain" ]; then
        while read -r cname d; do
            [ -n "${d:-}" ] || continue
            if [ "$d" = "$wildcard" ]; then
                printf '%s\n' "$cname"
                return 0
            fi
        done <<< "$names"
    fi
    return 1
}

wire_existing_cert() {
    local cert_name="$1"
    local cert_dir="/etc/letsencrypt/live/${cert_name}"
    if ! sudo test -f "$cert_dir/fullchain.pem" || ! sudo test -f "$cert_dir/privkey.pem"; then
        warn "Certificate '$cert_name' not found at $cert_dir"
        return 1
    fi
    log "Using existing certificate '$cert_name'"
    "$BENCH_BIN" --site "$SITE" set-config ssl_certificate "$cert_dir/fullchain.pem"
    "$BENCH_BIN" --site "$SITE" set-config ssl_certificate_key "$cert_dir/privkey.pem"
    setup_nginx_yes
    sudo nginx -t && sudo systemctl reload nginx
}

setup_ssl() {
    if [ "${SKIP_SSL:-0}" = "1" ]; then
        log "Skipping SSL setup (SKIP_SSL=1)"
        return 0
    fi

    # Explicit wildcard certificate name (if configured and present)
    if [ -n "${WILDCARD_CERT_NAME:-}" ]; then
        if wire_existing_cert "$WILDCARD_CERT_NAME"; then
            return 0
        fi
        warn "WILDCARD_CERT_NAME='$WILDCARD_CERT_NAME' not found; falling back"
    fi

    if ! command -v certbot >/dev/null 2>&1; then
        warn "certbot not installed; skipping SSL setup"
        return 0
    fi

    local covering
    covering="$(cert_covers_site "$SITE" || true)"
    if [ -n "$covering" ]; then
        log "Certificate '$covering' already covers $SITE; reusing it"
        wire_existing_cert "$covering" || true
        return 0
    fi

    log "Issuing SSL certificate for $SITE"
    if [ "${SSL_INTERACTIVE:-0}" = "1" ]; then
        sudo env "PATH=$PATH" "$BENCH_BIN" setup lets-encrypt "$SITE"
    else
        sudo env "PATH=$PATH" "$BENCH_BIN" setup lets-encrypt "$SITE" -n
    fi

    if ! sudo test -f "/etc/letsencrypt/live/$SITE/fullchain.pem"; then
        warn "Certificate for $SITE was not created. Re-run interactively:"
        warn "  sudo env \"PATH=\$PATH\" \"$(command -v bench)\" setup lets-encrypt $SITE"
    fi
    sudo nginx -t && sudo systemctl reload nginx
}

setup_ssl

# --- clear cache + restart ---------------------------------------------------
if [ "${SKIP_RESTART:-0}" != "1" ]; then
    log "Clearing cache and restarting services"
    "$BENCH_BIN" --site "$SITE" clear-cache || true
    if command -v supervisorctl >/dev/null 2>&1; then
        sudo supervisorctl restart all
    else
        warn "supervisorctl not found; skipping service restart"
    fi
else
    log "Skipping restart (SKIP_RESTART=1)"
fi

log "Done"
cat <<EOF

Site:        $SITE
URL:         https://$SITE
Admin user:  Administrator
Admin pass:  $ADMIN_PASSWORD
Bench:       $BENCH_PATH
EOF
