# Installing CashBuk ERP on Linux / Ubuntu WSL (Docker + Postgres)

This guide runs the CashBuk-branded ERPNext fork (`main-app` branch) locally with Docker Compose in **Ubuntu WSL**.
It uses the upstream `frappe_docker` stack + local overrides, with **Postgres** (not MariaDB), and bind-mounts this repo as the `erpnext` app (no `apps.json`, no custom image build).

## What you get

- ERPNext (develop image) + your local `healthy-erp` code mounted live
- Postgres 15 database (named Docker volume)
- Redis cache/queue
- Site name: `frontend`
- URL: `http://localhost:8080` (default)

---

## 1) Prerequisites (Ubuntu WSL)

- Windows 10/11 with WSL2 and an Ubuntu distro installed
- Ubuntu 22.04/24.04 recommended
- At least 8 GB RAM available to WSL (16 GB recommended)
- ~20 GB free disk space

Open Ubuntu WSL and work on the **Linux filesystem** (not `/mnt/c/...`) for best performance:

```bash
cd ~
pwd
# should look like /home/<you>
```

## 2) Install Docker Engine in Ubuntu WSL

Inside Ubuntu WSL:

```bash
# update packages
sudo apt-get update
sudo apt-get install -y ca-certificates curl git

# install Docker Engine
curl -fsSL https://get.docker.com | sudo sh

# enable/start Docker
# If your WSL has systemd enabled:
sudo systemctl enable --now docker
# If systemctl is not available in your WSL, use:
# sudo service docker start

# allow your user to run docker (then reopen your WSL terminal)
sudo usermod -aG docker "$USER"
```

After `usermod`, close and reopen Ubuntu WSL (or run `newgrp docker`), then verify:

```bash
docker --version
docker compose version
docker info >/dev/null && echo "Docker is running"
```

> If `docker info` fails with "Cannot connect to the Docker daemon", start it with `sudo systemctl start docker` (systemd WSL) or `sudo service docker start`.

## 3) Put the code on the Linux filesystem

Recommended layout:

```text
~/cashbuk/
  healthy-erp/        <- this repo (ERPNext fork, main-app)
  frappe_docker/      <- upstream clone (setup.sh can clone this automatically)
```

Clone/copy the repo to Linux filesystem and switch to `main-app`:

```bash
mkdir -p ~/cashbuk
cd ~/cashbuk

# if you already have the repo on Windows, you can clone from GitHub instead:
git clone https://github.com/HealthbukHQ/healthy-erp.git healthy-erp

cd ~/cashbuk/healthy-erp
git checkout main-app
git pull --ff-only origin main-app
```

If you prefer to copy an existing local Windows checkout into WSL, copy it to `~/cashbuk/healthy-erp` (avoid running from `/mnt/c/...`).

## 4) Configure environment (safe `.env`)

The deployment scripts read `deployment/.env` (git-ignored). **Do not commit `.env`.**

Create it from the example (or let `setup.sh` do it):

```bash
cd ~/cashbuk/healthy-erp/deployment
cp .env.example .env
```

Edit if needed:

```bash
nano .env
```

Important values:

```dotenv
CASHBUK_PORT=8080
CASHBUK_DEPLOYMENT_MODE=cloud          # or self_hosted
CASHBUK_APP_PATH=/home/<you>/cashbuk/healthy-erp
FRAPPE_DOCKER_DIR=/home/<you>/cashbuk/frappe_docker
DB_PASSWORD=admin
```

Notes:
- `CASHBUK_APP_PATH` must point to this repo root (the folder that contains `erpnext/`).
- `setup.sh` will create `.env` from `.env.example` if missing and will **not overwrite** an existing `.env`.

## 5) First-time setup (starts the Postgres stack)

```bash
cd ~/cashbuk/healthy-erp/deployment
chmod +x *.sh
bash ./setup.sh
```

What `setup.sh` does:
- creates `.env` from `.env.example` if missing (no overwrite)
- clones `frappe_docker` if missing
- starts the stack using:
  - `frappe_docker/pwd.yml`
  - `deployment/compose.local.yml`
  - `frappe_docker/overrides/compose.postgres.yaml`
  - `deployment/compose.postgres.yml`

## 6) Wait for site creation, then access the app

Watch site creation (first boot takes a few minutes):

```bash
cd ~/cashbuk/healthy-erp/deployment
./cashbuk-compose.sh logs -f create-site
```

Wait until you see:

```text
Current Site set to frontend
```

Then open:

- http://localhost:8080

Login:

- Username: `Administrator`
- Password: `admin`

If port `8080` is busy, change `CASHBUK_PORT` in `.env` and run:

```bash
./cashbuk-compose.sh up -d frontend
```

## 7) One-time post-start (mounted source repo)

Because this repo is bind-mounted as source (not a prebuilt image), run this once after first start (or after major frontend/schema changes):

```bash
cd ~/cashbuk/healthy-erp/deployment
./cashbuk-migrate.sh
./cashbuk-build.sh
```

This ensures DB schema/patches are applied and frontend assets are built.

## 8) Daily commands (simple)

Run from `~/cashbuk/healthy-erp/deployment`:

```bash
# start / resume
./cashbuk-compose.sh up -d

# status
./cashbuk-compose.sh ps

# logs
./cashbuk-compose.sh logs -f backend
./cashbuk-compose.sh logs -f

# stop (keeps data)
./cashbuk-compose.sh down

# restart app containers after Python changes (fast)
./cashbuk-refresh.sh --fast

# apply code changes (restart + migrate + clear cache)
./cashbuk-refresh.sh

# migrate only
./cashbuk-migrate.sh

# rebuild frontend assets (JS/CSS)
./cashbuk-build.sh

# backup (DB + files) to deployment/backups
./cashbuk-backup.sh
```

Manual equivalents (if you prefer raw commands):

```bash
# migrate
./cashbuk-compose.sh exec -T backend bench --site frontend migrate

# build assets
./cashbuk-compose.sh exec -T backend bash -lc 'export PATH=$(ls -d /home/frappe/.nvm/versions/node/*/bin | tail -1):$PATH; bench build --app erpnext'

# clear cache
./cashbuk-compose.sh exec -T backend bench --site frontend clear-cache
```

## 9) Stop / restart / reset

### Normal stop (safe, keeps data)

```bash
cd ~/cashbuk/healthy-erp/deployment
./cashbuk-compose.sh down
```

### Start again

```bash
cd ~/cashbuk/healthy-erp/deployment
./cashbuk-compose.sh up -d
```

### Full reset (DANGEROUS: deletes DB/site volumes)

**Never run `docker compose ... down -v` unless you intentionally want to wipe all data.**

If you really want a clean wipe:

```bash
cd ~/cashbuk/healthy-erp/deployment
./cashbuk-compose.sh down
docker volume rm frappe_docker_sites frappe_docker_db-data
./cashbuk-compose.sh up -d
```

(Volume names may vary by project name; check with `docker volume ls | grep frappe_docker` before removing.)

## 10) Troubleshooting (WSL)

- **Docker daemon not running**: `sudo service docker start` (or `sudo systemctl start docker` on systemd-enabled WSL).
- **Port already in use**: change `CASHBUK_PORT` in `.env`, then `./cashbuk-compose.sh up -d frontend`.
- **502 Bad Gateway after restart**: run `./cashbuk-refresh.sh --fast` (restarts frontend/nginx too) or `./cashbuk-compose.sh restart frontend`.
- **Site creation errors**: check `./cashbuk-compose.sh logs create-site` and `./cashbuk-compose.sh logs db`.
- **Schema mismatch / 500 after code changes**: run `./cashbuk-migrate.sh`.
- **Unstyled desk / missing bundle assets**: run `./cashbuk-build.sh` then hard refresh browser (`Ctrl+Shift+R`).
- **Slow / weird file behavior**: make sure the repo is on the Linux filesystem (`~/...`), not `/mnt/c/...`.
- **Permission issues on mounted files**: ensure files are readable (`chmod -R a+rX ~/cashbuk/healthy-erp` if needed).

## Security notes

- `deployment/.env` is local-only and git-ignored; do not commit it.
- `.env.example` contains no real secrets (defaults only).
- Change the default `Administrator` password after first login.
