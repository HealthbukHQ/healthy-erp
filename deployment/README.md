# CashBuk ERP - local deployment (Docker / WSL / Postgres)

This folder holds the deployment configuration for running the CashBuk-branded ERPNext fork locally.
It is the only place you configure it - `frappe_docker` stays an unmodified upstream clone.

## How it fits together

```text
cashbuk/
  healthy-erp/              <- this repo (ERPNext fork, CashBuk branding on main-app)
    deployment/             <- THIS folder: config, scripts, docs
  frappe_docker/            <- upstream clone (https://github.com/frappe/frappe_docker)
                               setup.sh clones it automatically if missing
```

At runtime, `docker compose` combines:

- `frappe_docker/pwd.yml` - upstream stack definition
- `deployment/compose.local.yml` - local overrides (develop image, bind-mount this repo as `erpnext`, port, restart policy)
- `frappe_docker/overrides/compose.postgres.yaml` - upstream Postgres override
- `deployment/compose.postgres.yml` - local Postgres adjustments (named volume, postgres db host/password wiring)

Settings are in `deployment/.env` (created from `.env.example`, git-ignored):

| Setting | Meaning |
| --- | --- |
| `CASHBUK_PORT` | Port the ERP is served on (default `8080`) |
| `CASHBUK_DEPLOYMENT_MODE` | `cloud` or `self_hosted` (default `cloud`) |
| `CASHBUK_APP_PATH` | Absolute path to this `healthy-erp` checkout (mounted as the `erpnext` app) |
| `FRAPPE_DOCKER_DIR` | Path to `frappe_docker` checkout (optional; default is sibling `frappe_docker`) |
| `DB_PASSWORD` | Postgres password used by the local stack (default `admin`) |

## Repo shape / what runs

- This repo is an **ERPNext fork** and is mounted into containers as `/home/frappe/frappe-bench/apps/erpnext`.
- No `apps.json` and no custom image build are required.
- The stack uses the `frappe/erpnext:develop` image and your local code is bind-mounted.
- Local setup is **Postgres-first** (not MariaDB).

## Quick start (Ubuntu WSL, recommended)

From Ubuntu WSL (repo on the Linux filesystem, e.g. `~/cashbuk/healthy-erp`):

```bash
cd ~/cashbuk/healthy-erp/deployment
bash ./setup.sh
```

`setup.sh` will:
- create `.env` from `.env.example` (without overwriting an existing `.env`)
- clone `frappe_docker` next to this repo if missing
- start the Postgres-based stack

Then watch first-time site creation:

```bash
./cashbuk-compose.sh logs -f create-site
```

Wait for `Current Site set to frontend`, then open `http://localhost:8080` (login: `Administrator` / `admin`).

Because this repo is mounted as source (no prebuilt frontend assets), run once after first start:

```bash
./cashbuk-compose.sh exec -T backend bench --site frontend migrate
./cashbuk-compose.sh exec -T backend bash -lc 'export PATH=$(ls -d /home/frappe/.nvm/versions/node/*/bin | tail -1):$PATH; bench build --app erpnext'
./cashbuk-refresh.sh --fast
```

## Simple commands (Linux/WSL)

Run from `deployment/`:

| Task | Command |
| --- | --- |
| First-time setup + start | `bash ./setup.sh` |
| Start / resume | `./cashbuk-compose.sh up -d` |
| Stop (data kept) | `./cashbuk-compose.sh down` |
| Status | `./cashbuk-compose.sh ps` |
| Logs (all) | `./cashbuk-compose.sh logs -f` |
| Logs (backend) | `./cashbuk-compose.sh logs -f backend` |
| Restart app containers (fast) | `./cashbuk-refresh.sh --fast` |
| Refresh (restart + migrate + clear cache) | `./cashbuk-refresh.sh` |
| Migrate | `./cashbuk-migrate.sh` |
| Build assets | `./cashbuk-build.sh` |
| Backup | `./cashbuk-backup.sh` |
| Deploy latest branch (server) | `bash ./deploy.sh [branch]` |

Useful manual equivalents:

```bash
# migrate
./cashbuk-compose.sh exec -T backend bench --site frontend migrate

# build frontend assets
./cashbuk-compose.sh exec -T backend bash -lc 'export PATH=$(ls -d /home/frappe/.nvm/versions/node/*/bin | tail -1):$PATH; bench build --app erpnext'

# clear cache
./cashbuk-compose.sh exec -T backend bench --site frontend clear-cache
```

## Data safety

**Never run `docker compose ... down -v`** (and never add `-v` to `cashbuk-compose.sh down`) unless you intentionally want to wipe all site/database volumes.

## Files

| File | Purpose |
| --- | --- |
| `setup.sh` | One-time Linux/WSL setup: create `.env`, clone `frappe_docker`, start stack |
| `cashbuk-compose.sh` | Linux wrapper for `docker compose` (pwd.yml + local + postgres overrides) |
| `cashbuk-refresh.sh` | Restart app containers, optionally migrate, clear cache |
| `cashbuk-migrate.sh` | Run `bench migrate` + clear cache |
| `cashbuk-build.sh` | Build ERPNext frontend assets + clear cache |
| `cashbuk-backup.sh` | Backup site DB + files to `deployment/backups` |
| `deploy.sh` | Pull/deploy a branch, migrate, build, restart, health-check |
| `compose.local.yml` | Local overrides (bind mount ERPNext fork, ports, restart policy) |
| `compose.postgres.yml` | Local Postgres override (volume/db wiring) |
| `.env.example` | Safe example config (copy to `.env`) |
| `INSTALLATION-LINUX.md` | Step-by-step Ubuntu WSL install/run guide |
| `*.ps1` | Windows helper scripts (rebranded); Linux/WSL flow is preferred |

## Notes

- Default site name is `frontend` (from `pwd.yml`/create-site command).
- The repo is mounted live; Python changes usually need a restart (`./cashbuk-refresh.sh --fast`), and JS/CSS changes need a build + hard refresh.
- For full WSL setup/reset troubleshooting, see `INSTALLATION-LINUX.md`.
