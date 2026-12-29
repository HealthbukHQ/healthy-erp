#!/usr/bin/env bash
# First-time native (non-Docker) site setup. Run as the frappe user after provision.sh.
#
#   bash /opt/healthbuk/healthy-erp/deployment/native/setup.sh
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
FRAPPE_BRANCH="${FRAPPE_BRANCH:-develop}"
PYTHON_VERSION="${PYTHON_VERSION:-3.14}"
UV_PYTHON_INSTALL_DIR="${UV_PYTHON_INSTALL_DIR:-/usr/local/share/uv/python}"
REPO_URL="${REPO_URL:-https://github.com/HealthbukHQ/healthy-erp.git}"
REPO_BRANCH="${REPO_BRANCH:-main}"
HEALTHBUK_DEPLOYMENT_MODE="${HEALTHBUK_DEPLOYMENT_MODE:-cloud}"
DB_ROOT_USERNAME="${DB_ROOT_USERNAME:-postgres}"

export PATH="$HOME/.local/bin:/usr/local/bin:$PATH"
export FRAPPE_BENCH_PATH="$BENCH_PATH"
export FRAPPE_BENCH_ROOT="$BENCH_PATH"

if ! grep -q 'FRAPPE_BENCH_ROOT' "$HOME/.bashrc" 2>/dev/null; then
    printf '\nexport FRAPPE_BENCH_PATH="%s"\nexport FRAPPE_BENCH_ROOT="%s"\n' "$BENCH_PATH" "$BENCH_PATH" >> "$HOME/.bashrc"
fi

log() {
    printf '\n==> %s\n' "$*"
}

if [ "$(id -u)" -eq 0 ]; then
    echo "Run setup.sh as the frappe user, not root." >&2
    exit 1
fi

if [ -z "${DB_ROOT_PASSWORD:-}" ] || [ -z "${ADMIN_PASSWORD:-}" ]; then
    echo "Missing DB_ROOT_PASSWORD or ADMIN_PASSWORD in $ENV_FILE." >&2
    exit 1
fi

log "Preparing bench at $BENCH_PATH"
if [ ! -x "$BENCH_PATH/env/bin/python" ] || [ ! -d "$BENCH_PATH/apps/frappe" ]; then
    if [ -d "$BENCH_PATH" ]; then
        log "Removing incomplete bench directory at $BENCH_PATH"
        rm -rf "$BENCH_PATH"
    fi
    mkdir -p "$(dirname "$BENCH_PATH")"
    PYTHON_BIN=$(UV_PYTHON_INSTALL_DIR="$UV_PYTHON_INSTALL_DIR" uv python find "$PYTHON_VERSION")
    cd "$(dirname "$BENCH_PATH")"
    bench init --skip-redis-config-generation --frappe-branch "$FRAPPE_BRANCH" \
        --python "$PYTHON_BIN" "$(basename "$BENCH_PATH")"
fi

cd "$BENCH_PATH"

log "Linking the HealthBuk ERP checkout into bench"
if [ ! -d "$APP_PATH/erpnext" ]; then
    echo "App checkout not found at $APP_PATH" >&2
    exit 1
fi
if [ ! -L "$BENCH_PATH/apps/erpnext" ] || [ "$(readlink -f "$BENCH_PATH/apps/erpnext")" != "$(readlink -f "$APP_PATH")" ]; then
    rm -rf "$BENCH_PATH/apps/erpnext"
    ln -s "$APP_PATH" "$BENCH_PATH/apps/erpnext"
fi
# erpnext's islands package links to ../../frappe/ui, which expects frappe
# to be a sibling of the app checkout. Expose it next to the external repo.
FRAPPE_SIBLING="$(dirname "$APP_PATH")/frappe"
if [ ! -d "$FRAPPE_SIBLING" ]; then
    ln -sfn "$BENCH_PATH/apps/frappe" "$FRAPPE_SIBLING"
fi
APP_FILE="$BENCH_PATH/sites/apps.txt"
touch "$APP_FILE"
if ! grep -qx 'erpnext' "$APP_FILE"; then
    if [ -s "$APP_FILE" ] && [ -n "$(tail -c 1 "$APP_FILE")" ]; then
        printf '\n' >> "$APP_FILE"
    fi
    printf 'erpnext\n' >> "$APP_FILE"
fi

log "Installing Python and Node dependencies"
uv pip install --python "$BENCH_PATH/env/bin/python" -e "$APP_PATH"
(cd "$APP_PATH" && yarn install --frozen-lockfile --production=false --ignore-scripts)
(cd "$APP_PATH/banking" && yarn install --frozen-lockfile --production=false)
(cd "$APP_PATH/islands" && yarn install --frozen-lockfile --production=false)

log "Configuring bench database and Redis connections"
bench set-config -g db_host 127.0.0.1
bench set-config -gp db_port 5432
bench set-config -g root_login "$DB_ROOT_USERNAME"
bench set-config -g root_password "$DB_ROOT_PASSWORD"
bench set-config -g redis_cache redis://127.0.0.1:6379
bench set-config -g redis_queue redis://127.0.0.1:6379/1
bench set-config -g redis_socketio redis://127.0.0.1:6379/1
bench set-config -gp socketio_port 9000
bench set-config -g webserver_host 127.0.0.1
bench set-config -gp webserver_port 8000

log "Creating site $SITE_NAME"
if [ ! -f "$BENCH_PATH/sites/$SITE_NAME/site_config.json" ]; then
    if [ -d "$BENCH_PATH/sites/$SITE_NAME" ]; then
        log "Removing incomplete site directory at $BENCH_PATH/sites/$SITE_NAME"
        rm -rf "$BENCH_PATH/sites/$SITE_NAME"
    fi
    bench new-site "$SITE_NAME" \
        --db-type postgres \
        --db-root-username "$DB_ROOT_USERNAME" \
        --db-root-password "$DB_ROOT_PASSWORD" \
        --admin-password "$ADMIN_PASSWORD" \
        --install-app erpnext \
        --set-default
fi
bench --site "$SITE_NAME" set-config healthbuk_deployment_mode "$HEALTHBUK_DEPLOYMENT_MODE"

log "Running migrations and building frontend assets"
bench --site "$SITE_NAME" migrate
bench build --app erpnext

log "Configuring production nginx and supervisor services"
if ! command -v ansible >/dev/null 2>&1 || ! command -v fail2ban-client >/dev/null 2>&1; then
    log "Installing ansible and fail2ban"
    sudo -n env DEBIAN_FRONTEND=noninteractive apt-get update
    sudo -n env DEBIAN_FRONTEND=noninteractive apt-get install -y ansible fail2ban
fi
bench config restart_supervisor_on_update on
bench config restart_systemd_on_update off
sudo -n systemctl enable --now redis-server
sudo -n rm -f /etc/nginx/sites-enabled/default
# Pass the frappe PATH through sudo so bench can resolve its own executable
# when rendering supervisor commands.
sudo -n env PATH="$PATH" "$(command -v bench)" setup production "$USER" --yes
# Use the system Redis service instead of bench-managed Redis instances.
bench setup supervisor --user "$USER" --yes --skip-redis
sudo -n systemctl reload nginx
sudo -n supervisorctl reread
sudo -n supervisorctl update
sudo -n supervisorctl restart all || true

log "Native setup complete"
cat <<EOF

Site:       $SITE_NAME
Bench:      $BENCH_PATH
App:        $APP_PATH
URL:        http://<server-ip>:${NATIVE_HTTP_PORT:-80}
Admin user: Administrator
Admin pass: $ADMIN_PASSWORD (stored in $ENV_FILE)
EOF
