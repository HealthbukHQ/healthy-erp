# CashBuk ERP - Bare-Metal Multi-Tenant Production (Ubuntu + Postgres)

This guide sets up **one Frappe bench** on a single Ubuntu server, serving **multiple client sites** (one database per site) on the same codebase. Updates are applied once to the bench and migrated across all sites.

This is the production pattern for:

- one EC2/server
- Postgres
- DNS-based multitenancy (`site name = hostname`)
- `main-app` branch of `HealthbukHQ/healthy-erp`

## Architecture

```text
EC2 (Ubuntu)
└── /home/frappe/frappe-bench          # one bench, one Python/Node env
    ├── apps/frappe                    # Frappe (v17 dev line)
    ├── apps/erpnext                   # this repo (main-app)
    └── sites/
        ├── common_site_config.json    # shared config (DB/Redis/dns_multitenant)
        ├── cb.healthbuk.com/          # demo/main site (its own Postgres DB)
        ├── client1.cb.healthbuk.com/  # client site
        └── client2.cb.healthbuk.com/  # client site
```

Routing is by Host header (DNS multitenant): `cb.healthbuk.com` -> `sites/cb.healthbuk.com`.

## Prerequisites

- Ubuntu server (latest LTS) with sudo access
- DNS control (Cloudflare DNS-only is fine): A record(s) pointing to the server Elastic IP
- EC2/security group inbound: `22` (your IP), `80`, `443`
- Postgres, Redis, nginx, supervisor installed (or install as below)
- A `frappe` Linux user for bench operations

## 1. Prepare the server (as sudo user)

Install/confirm base packages:

```bash
sudo apt update
sudo apt install -y git python3-dev python3-venv python3-pip python3-setuptools \
  pkg-config xvfb libfontconfig libpq-dev build-essential \
  redis-server nginx supervisor curl

# Node + Yarn (modern LTS compatible with Frappe v17)
curl -fsSL https://deb.nodesource.com/setup_20.x | sudo -E bash -
sudo apt install -y nodejs
sudo npm install -g yarn

# services
sudo systemctl enable --now postgresql redis-server nginx supervisor

# bench CLI
sudo pip3 install -U frappe-bench
bench --version
```

Create the bench user if needed:

```bash
sudo adduser frappe
sudo usermod -aG sudo frappe
```

## 2. Prepare PostgreSQL

Frappe creates site databases over TCP, so Postgres must accept password auth on localhost and the `postgres` (root) password must be known.

```bash
sudo systemctl status postgresql --no-pager
sudo ss -lntp | grep 5432

# set/confirm the postgres superuser password (used by bench to create site DBs)
sudo -u postgres psql -c "ALTER USER postgres WITH PASSWORD '<DB_ROOT_PASSWORD>';"

# confirm pg_hba allows password auth for localhost TCP
PG_HBA=$(sudo -u postgres psql -tAc "show hba_file")
sudo grep -nE '^(host).*127\.0\.0\.1/32' "$PG_HBA"
# expected method: scram-sha-256 (or md5). If needed, edit that line, then:
# sudo systemctl reload postgresql

# verify bench-style TCP auth works
PGPASSWORD='<DB_ROOT_PASSWORD>' psql -h 127.0.0.1 -U postgres -d postgres -c "select 1;"
```

## 3. (If replacing an old bench) Remove the old bench only

Do this only when intentionally replacing an existing bench. Keep Postgres/Redis/LetsEncrypt unless you mean to remove them.

```bash
sudo supervisorctl stop all || true

# remove old bench service configs (names vary)
sudo rm -f /etc/supervisor/conf.d/frappe-bench.conf
sudo rm -f /etc/nginx/conf.d/frappe-bench.conf
sudo rm -f /etc/nginx/sites-enabled/frappe* /etc/nginx/sites-available/frappe* 2>/dev/null || true
sudo supervisorctl reread && sudo supervisorctl update
sudo nginx -t && sudo systemctl reload nginx

# remove old bench directory
rm -rf /home/frappe/frappe-bench      # or the old bench path
```

Do **not** delete `/etc/letsencrypt/`.

## 4. Initialize the bench (as `frappe`)

ERPNext 17 in this repo requires Frappe `>=17.0.0-dev,<18.0.0`. Use Frappe `develop` (the v17 dev line).

```bash
sudo su - frappe
cd ~

bench init frappe-bench --frappe-branch develop --python python3
cd ~/frappe-bench

# get the CashBuk ERPNext app (main-app)
bench get-app erpnext --branch main-app https://github.com/HealthbukHQ/healthy-erp.git

# ensure app is installed in the bench env
./env/bin/pip install -e apps/erpnext
```

`bench get-app` clones the app into `~/frappe-bench/apps/erpnext` — that clone is the deploy target for updates.

## 5. Configure bench for Postgres + multitenancy

```bash
cd ~/frappe-bench

# Postgres
bench set-config -g db_host 127.0.0.1
bench set-config -gp db_port 5432
bench set-config -g root_login postgres
bench set-config -g root_password '<DB_ROOT_PASSWORD>'

# Redis
bench set-config -g redis_cache redis://127.0.0.1:6379
bench set-config -g redis_queue redis://127.0.0.1:6379/1
bench set-config -g redis_socketio redis://127.0.0.1:6379/1

# DNS multitenancy (Host header -> site name)
bench config dns_multitenant on

# scheduler + restart behavior
bench config -g enable_scheduler 1
bench config restart_supervisor_on_update on
bench config restart_systemd_on_update off
```

## 6. Create sites

Name each site as the hostname it will serve. Create the demo/main site first:

```bash
cd ~/frappe-bench

bench new-site cb.healthbuk.com \
  --db-type postgres \
  --db-root-username postgres \
  --db-root-password '<DB_ROOT_PASSWORD>' \
  --admin-password '<STRONG_ADMIN_PASSWORD>' \
  --install-app erpnext
```

Add a client site later with the same pattern:

```bash
bench new-site client1.cb.healthbuk.com \
  --db-type postgres \
  --db-root-username postgres \
  --db-root-password '<DB_ROOT_PASSWORD>' \
  --admin-password '<STRONG_ADMIN_PASSWORD>' \
  --install-app erpnext
```

Each site gets its own Postgres database and its own `sites/<hostname>/site_config.json`.

## 7. Build assets

```bash
cd ~/frappe-bench
bench build
```

This is required on a fresh source install (and after frontend changes).

## 8. Set up production (nginx + supervisor)

`bench` may not be on root's PATH; run it with the resolved path:

```bash
cd ~/frappe-bench
sudo env "PATH=$PATH" "$(which bench)" setup production frappe

bench setup nginx
sudo nginx -t && sudo systemctl reload nginx
sudo supervisorctl status
```

Make sure nginx can traverse the bench path:

```bash
chmod 755 /home/frappe
chmod 755 /home/frappe/frappe-bench
```

## 9. DNS

Point DNS to the server's Elastic IP (Cloudflare DNS-only/grey cloud works well with Let's Encrypt HTTP-01):

- `A` `cb.healthbuk.com` -> `<EC2_ELASTIC_IP>`
- Optional wildcard for easy onboarding: `A` `*.cb.healthbuk.com` -> `<EC2_ELASTIC_IP>`

## 10. SSL (Let's Encrypt)

After HTTP is working for the hostname:

```bash
cd ~/frappe-bench
sudo env "PATH=$PATH" "$(which bench)" setup lets-encrypt cb.healthbuk.com
# or: sudo certbot --nginx -d cb.healthbuk.com

sudo nginx -t && sudo systemctl reload nginx
curl -I https://cb.healthbuk.com
```

Repeat per new client hostname (or use a wildcard cert via DNS-01 if you manage renewal automation).

## 11. Verify

```bash
sudo supervisorctl status
bench --site all list-apps
curl -I https://cb.healthbuk.com
```

## Day-2 operations

### Deploy/update code to all sites

```bash
sudo su - frappe
cd ~/frappe-bench/apps/erpnext
git fetch origin
git checkout main-app
git pull --ff-only origin main-app

cd ~/frappe-bench
./env/bin/pip install -e apps/erpnext          # when Python deps change
bench --site all migrate                        # migrate every site
bench build --app erpnext                       # when JS/CSS/assets change
bench --site all clear-cache
sudo supervisorctl restart all
```

### Add a new client

```bash
cd ~/frappe-bench
bench new-site <client>.cb.healthbuk.com --db-type postgres --db-root-username postgres --db-root-password '<DB_ROOT_PASSWORD>' --admin-password '<STRONG_ADMIN_PASSWORD>' --install-app erpnext
bench setup nginx
sudo nginx -t && sudo systemctl reload nginx
sudo certbot --nginx -d <client>.cb.healthbuk.com
```

### Backups

```bash
cd ~/frappe-bench
bench --site cb.healthbuk.com backup --with-files
# repeat per site, or script over `ls sites`
```

Store backups off-server (e.g. S3) and test restores periodically.

### GitHub Actions deploy

The repo includes `.github/workflows/deploy-aws.yml` (push to `main-app`) which runs `deployment/native/deploy.sh` over SSH. For this multi-tenant layout:

- set `DEPLOY_PATH` to the server checkout containing this script
- set `BENCH_PATH` to `/home/frappe/frappe-bench`
- set `APP_PATH` to `/home/frappe/frappe-bench/apps/erpnext` (or your chosen checkout)
- use `SITE_NAME`/migrate behavior appropriate for all sites (`--site all`) rather than a single `frontend` site

See `deployment/native/deploy.sh` and `deployment/native/README.md` for the script/env details.

## Notes

- Keep `sites/common_site_config.json` permissions tight (contains DB root password).
- Do not run `bench` as root directly; use the `frappe` user and `sudo env "PATH=$PATH" "$(which bench)" ...` for system-level bench commands.
- Keep `/etc/letsencrypt/` intact when replacing benches.
- Ensure shell env vars point to the active bench: `FRAPPE_BENCH_PATH=/home/frappe/frappe-bench` and `FRAPPE_BENCH_ROOT=/home/frappe/frappe-bench`.
