#!/usr/bin/env bash
# One-time server provisioning for a native (non-Docker) HealthBuk ERP install.
#
# Run on a fresh Ubuntu 24.04 server as a sudo-capable user:
#   sudo bash deployment/native/provision.sh
#
# Optional environment overrides:
#   FRAPPE_USER=frappe
#   BASE_DIR=/opt/healthbuk
#   APP_PATH=/opt/healthbuk/healthy-erp
#   BENCH_PATH=/opt/healthbuk/frappe-bench
#   SITE_NAME=frontend
#   FRAPPE_BRANCH=develop
#   NODE_MAJOR=24
#   PYTHON_VERSION=3.14
#   DB_ROOT_PASSWORD=...       (randomly generated if omitted)
#   ADMIN_PASSWORD=...         (randomly generated if omitted)
#   DEPLOY_PUBLIC_KEY="ssh-ed25519 ..."   (optional GitHub Actions deploy key)
set -euo pipefail

if [ "${EUID}" -ne 0 ]; then
    echo "Run this script with sudo/root." >&2
    exit 1
fi

FRAPPE_USER="${FRAPPE_USER:-frappe}"
BASE_DIR="${BASE_DIR:-/opt/healthbuk}"
APP_PATH="${APP_PATH:-/opt/healthbuk/healthy-erp}"
BENCH_PATH="${BENCH_PATH:-/opt/healthbuk/frappe-bench}"
SITE_NAME="${SITE_NAME:-frontend}"
FRAPPE_BRANCH="${FRAPPE_BRANCH:-develop}"
NODE_MAJOR="${NODE_MAJOR:-24}"
PYTHON_VERSION="${PYTHON_VERSION:-3.14}"
UV_PYTHON_INSTALL_DIR="${UV_PYTHON_INSTALL_DIR:-/usr/local/share/uv/python}"
HEALTHBUK_DEPLOYMENT_MODE="${HEALTHBUK_DEPLOYMENT_MODE:-cloud}"
NATIVE_HTTP_PORT="${NATIVE_HTTP_PORT:-80}"
ENV_FILE="/home/${FRAPPE_USER}/.healthbuk-native.env"

log() {
    printf '\n==> %s\n' "$*"
}

log "Installing base packages"
export DEBIAN_FRONTEND=noninteractive
apt-get update
apt-get upgrade -y
apt-get install -y --no-install-recommends \
    build-essential ca-certificates curl git gnupg jq pkg-config software-properties-common \
    python3 python3-dev python3-venv python3-pip \
    libffi-dev libssl-dev zlib1g-dev libjpeg-dev libpq-dev libmariadb-dev \
    libxrender1 libxext6 libfontconfig1 libfreetype6 \
    libcairo2 libpango-1.0-0 libpangocairo-1.0-0 libgdk-pixbuf-2.0-0 shared-mime-info \
    libc6-dev libsqlite3-dev \
    postgresql postgresql-contrib redis-server nginx supervisor \
    ansible fail2ban ufw

if apt-cache show wkhtmltopdf >/dev/null 2>&1; then
    apt-get install -y --no-install-recommends wkhtmltopdf || true
fi

log "Creating 4 GB swap (recommended for t3.medium during asset builds)"
if ! swapon --show | grep -q .; then
    if [ ! -f /swapfile ]; then
        fallocate -l 4G /swapfile || dd if=/dev/zero of=/swapfile bs=1M count=4096 status=none
        chmod 600 /swapfile
        mkswap /swapfile
    fi
    swapon /swapfile
    grep -q '/swapfile' /etc/fstab || echo '/swapfile none swap sw 0 0' >> /etc/fstab
fi

log "Installing Node.js ${NODE_MAJOR} and Yarn"
curl -fsSL "https://deb.nodesource.com/setup_${NODE_MAJOR}.x" | bash -
apt-get install -y nodejs
npm install -g yarn
node --version
yarn --version

log "Installing uv and Python ${PYTHON_VERSION}"
if [ ! -x /usr/local/bin/uv ]; then
    curl -LsSf https://astral.sh/uv/install.sh | sh
    if [ -x /root/.local/bin/uv ]; then
        install -m 755 /root/.local/bin/uv /usr/local/bin/uv
    fi
fi
UV_PYTHON_INSTALL_DIR="$UV_PYTHON_INSTALL_DIR" uv python install "$PYTHON_VERSION"

log "Creating ${FRAPPE_USER} user"
if ! id "$FRAPPE_USER" >/dev/null 2>&1; then
    useradd --create-home --shell /bin/bash "$FRAPPE_USER"
fi
mkdir -p "/home/${FRAPPE_USER}/.ssh"
chmod 700 "/home/${FRAPPE_USER}/.ssh"

if [ -n "${DEPLOY_PUBLIC_KEY:-}" ]; then
    printf '%s\n' "$DEPLOY_PUBLIC_KEY" >> "/home/${FRAPPE_USER}/.ssh/authorized_keys"
    sort -u -o "/home/${FRAPPE_USER}/.ssh/authorized_keys" "/home/${FRAPPE_USER}/.ssh/authorized_keys"
    chmod 600 "/home/${FRAPPE_USER}/.ssh/authorized_keys"
fi
chown -R "${FRAPPE_USER}:${FRAPPE_USER}" "/home/${FRAPPE_USER}/.ssh"

if [ ! -f "/etc/sudoers.d/healthbuk-${FRAPPE_USER}" ]; then
    printf '%s ALL=(ALL) NOPASSWD:ALL\n' "$FRAPPE_USER" > "/etc/sudoers.d/healthbuk-${FRAPPE_USER}"
    chmod 440 "/etc/sudoers.d/healthbuk-${FRAPPE_USER}"
fi

log "Creating application directories"
mkdir -p "$BASE_DIR"
if [ -d "$APP_PATH" ]; then
    chown -R "${FRAPPE_USER}:${FRAPPE_USER}" "$APP_PATH"
fi
chown "${FRAPPE_USER}:${FRAPPE_USER}" "$BASE_DIR"

log "Saving native deployment environment"
if [ -f "$ENV_FILE" ]; then
    # shellcheck disable=SC1090
    set -a
    . "$ENV_FILE"
    set +a
fi
DB_ROOT_PASSWORD="${DB_ROOT_PASSWORD:-$(openssl rand -hex 16)}"
ADMIN_PASSWORD="${ADMIN_PASSWORD:-$(openssl rand -hex 12)}"
if [ ! -f "$ENV_FILE" ]; then
    cat > "$ENV_FILE" <<EOF
FRAPPE_USER=${FRAPPE_USER}
BASE_DIR=${BASE_DIR}
APP_PATH=${APP_PATH}
BENCH_PATH=${BENCH_PATH}
SITE_NAME=${SITE_NAME}
FRAPPE_BRANCH=${FRAPPE_BRANCH}
PYTHON_VERSION=${PYTHON_VERSION}
UV_PYTHON_INSTALL_DIR=${UV_PYTHON_INSTALL_DIR}
HEALTHBUK_DEPLOYMENT_MODE=${HEALTHBUK_DEPLOYMENT_MODE}
NATIVE_HTTP_PORT=${NATIVE_HTTP_PORT}
DB_ROOT_USERNAME=postgres
DB_ROOT_PASSWORD=${DB_ROOT_PASSWORD}
ADMIN_PASSWORD=${ADMIN_PASSWORD}
EOF
    chmod 600 "$ENV_FILE"
    chown "${FRAPPE_USER}:${FRAPPE_USER}" "$ENV_FILE"
fi

log "Installing bench CLI for ${FRAPPE_USER}"
sudo -u "$FRAPPE_USER" -H env PATH="/usr/local/bin:/usr/bin:/bin" \
    UV_PYTHON_INSTALL_DIR="$UV_PYTHON_INSTALL_DIR" \
    bash -lc 'export PATH="/home/'"${FRAPPE_USER}"'/.local/bin:$PATH"; uv tool install --python "$(uv python find '"${PYTHON_VERSION}"')" frappe-bench'
if ! grep -q '.local/bin' "/home/${FRAPPE_USER}/.bashrc"; then
    echo 'export PATH="$HOME/.local/bin:$PATH"' >> "/home/${FRAPPE_USER}/.bashrc"
fi

log "Configuring PostgreSQL"
systemctl enable --now postgresql
sudo -u postgres psql -v ON_ERROR_STOP=1 -c "ALTER USER postgres WITH PASSWORD '${DB_ROOT_PASSWORD}';"
PG_HBA=$(sudo -u postgres psql -tAc "show hba_file;")
sed -i 's/^host\s\+all\s\+all\s\+127.0.0.1\/32\s\+.*/host all all 127.0.0.1\/32 scram-sha-256/' "$PG_HBA"
systemctl reload postgresql

log "Configuring Redis"
systemctl enable --now redis-server

log "Configuring firewall"
ufw allow OpenSSH >/dev/null 2>&1 || true
ufw allow "${NATIVE_HTTP_PORT}/tcp" >/dev/null 2>&1 || true
ufw allow 443/tcp >/dev/null 2>&1 || true
ufw --force enable >/dev/null

log "Provisioning complete"
cat <<EOF

Next steps:
  1. Log in as ${FRAPPE_USER}:
       sudo -iu ${FRAPPE_USER}
  2. Run the site setup script:
       bash ${APP_PATH}/deployment/native/setup.sh
  3. Credentials are stored in:
       ${ENV_FILE}
  4. Add your GitHub Actions public key to ${FRAPPE_USER}'s authorized_keys if you did not pass DEPLOY_PUBLIC_KEY.
EOF
