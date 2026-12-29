# Installing HealthBuk ERP on Linux

Target: an Ubuntu/Debian server that hosts the ERP for a client (offline / LAN is supported).
Follow the steps in this order. All commands run from `healthy-erp/deployment`.

The PowerShell scripts are Windows-only. On Linux use the `.sh` scripts in this folder -
they do the same thing.

---

## 0. What you are installing

A Docker stack with these containers:

| Container | What it does |
| --- | --- |
| `frontend` | nginx - the web UI (port **8080** by default) |
| `backend` | gunicorn - the Frappe/ERPNext web API |
| `websocket` | realtime updates (Socket.IO) |
| `queue-long` / `queue-short` | background workers |
| `scheduler` | runs scheduled jobs |
| `db` | PostgreSQL 15 - the database |
| `redis-cache` / `redis-queue` | caches and job queue |

The site inside is called `frontend`. The ERPNext code comes from this `healthy-erp` repo and is
mounted into the containers, so whatever branch is checked out is what runs.

### Deployment mode

Set the mode in `deployment/.env` before starting:

```dotenv
HEALTHBUK_DEPLOYMENT_MODE=cloud
```

- `cloud` - shared HealthBuk platform, many facilities, superadmin.
- `self_hosted` - single-tenant installation for one hospital/facility.

For a hospital running its own copy, use `self_hosted`. Default is `cloud`.
You can also set it on the bench: `bench --site frontend set-config healthbuk_deployment_mode self_hosted`.

## 1. Prerequisites

- Ubuntu 22.04 / 24.04 or Debian 12 (64-bit)
- 8 GB RAM minimum, **16 GB recommended** (the stack uses ~3-4 GB)
- 20 GB free disk space
- Internet access **once** to download the Docker images (unless you have an image archive, see step 4)
- `sudo` rights

## 2. Install Docker and Git

```bash
curl -fsSL https://get.docker.com | sudo sh
sudo systemctl enable --now docker
sudo usermod -aG docker "$USER"     # log out/in afterwards so docker works without sudo
sudo apt install -y git
docker --version && docker compose version
```

## 3. Put the code in place

Recommended layout:

```text
/opt/healthbuk/
    healthy-erp/          <- clone of your ERPNext fork (contains deployment/)
        deployment/       <- config, scripts, this guide
    frappe_docker/        <- upstream stack - setup.sh clones it for you if missing
```

```bash
sudo mkdir -p /opt/healthbuk && sudo chown "$USER" /opt/healthbuk
cd /opt/healthbuk
git clone https://github.com/HealthbukHQ/healthy-erp.git healthy-erp
cd healthy-erp
git switch <release-branch-or-tag>
cd deployment
```

This server deploys directly from GitHub (if the repo is private, configure a deploy key or use a
token in the clone URL). To update later: `git fetch && git switch <new-branch-or-tag>`.

If the folders are not side by side, copy `.env.example` to `.env` and set
`FRAPPE_DOCKER_DIR` and `HEALTHBUK_APP_PATH`.

## 4. Offline install: load the Docker images

On a machine with internet access:

```bash
docker pull frappe/erpnext:develop postgres:15.17 redis:6.2-alpine
docker save -o healthbuk-images.tar frappe/erpnext:develop postgres:15.17 redis:6.2-alpine
```

Copy `healthbuk-images.tar` to the server, then:

```bash
docker load -i healthbuk-images.tar
```

Skip this step if the server has internet - Docker downloads the images automatically.

## 5. First start

```bash
./setup.sh
```

It creates `.env`, clones `frappe_docker` next to `healthy-erp` if missing, and starts the stack.
The first start creates the site - it takes a few minutes. Watch it:

```bash
docker logs -f frappe_docker-create-site-1
```

Wait for `Current Site set to frontend`. If it exits with an error instead, fix the cause and run
`./healthbuk-compose.sh up -d` again (site creation retries as long as the site folder does not exist).

Then open <http://localhost:8080>. Login: **Administrator / admin**.

The site is installed directly from the mounted `healthy-erp` code, so its schema, patches
and HealthBuk hooks are in place from the start. The mounted repo has no built frontend
assets, so run the update sequence in section 10 **once after the first start** (migrate +
build + restart). Without `bench build` the erpnext bundle 404s and the desk throws errors
like `Invalid expression set in filter ...` on unstyled pages. If you instead get a 500 on
first login (`SessionBootFailed` / `column ... does not exist`), the site was created
without the mounted code - the same migrate step brings it in sync.

## 6. Secure and configure the site

1. Change the Administrator password immediately:
   *Settings > Users > Administrator > Change Password*.
2. Create the company (*Setup > Company*), users and roles the client needs.

## 7. Set the URL, port and firewall

```bash
# port: edit .env, then republish the frontend
sed -i 's/^HEALTHBUK_PORT=.*/HEALTHBUK_PORT=8080/' .env
./healthbuk-compose.sh up -d frontend

# friendly name on this server (other PCs need the same line in their hosts file / router DNS)
echo "127.0.0.1 healthbuk.local" | sudo tee -a /etc/hosts

# open the port for the LAN
sudo ufw allow 8080/tcp
```

Access:
- server: <http://healthbuk.local:8080>
- other PCs on the LAN: `http://<server-ip>:8080` (or add `<server-ip> healthbuk.local` to
  their hosts file / router DNS)

## 8. Start automatically at boot

Nothing to install: Docker is a systemd service and the containers use `restart: unless-stopped`.

```bash
sudo systemctl enable --now docker
# after a reboot:
cd /opt/healthbuk/healthy-erp/deployment && ./healthbuk-compose.sh ps
```

The stack comes back by itself after a reboot. Use `./healthbuk-compose.sh stop` only if you want
it to stay down.

## 9. Backups

```bash
./healthbuk-backup.sh
```

Copies a database + files backup to `deployment/backups`. Daily cron example (`crontab -e`):

```cron
0 2 * * * cd /opt/healthbuk/healthy-erp/deployment && ./healthbuk-backup.sh >> backup.log 2>&1
```

## 10. Daily operation

| Task | Command |
| --- | --- |
| Start / resume | `./healthbuk-compose.sh up -d` |
| Stop (data kept) | `./healthbuk-compose.sh down` |
| Status | `./healthbuk-compose.sh ps` |
| Logs | `./healthbuk-compose.sh logs -f backend` |
| Backup | `./healthbuk-backup.sh` |
| Apply code changes | `./healthbuk-refresh.sh` (`--fast` skips migrate) |
| Deploy from GitHub | `bash ./deploy.sh [branch]` |

Deploy sequence (pull from GitHub, migrate, build, restart, health-check):

```bash
cd /opt/healthbuk/healthy-erp/deployment
bash ./deploy.sh                    # deploy current branch
bash ./deploy.sh develop            # deploy a specific branch
# or manually:
git -C .. fetch origin develop && git -C .. merge --ff-only origin/develop
./healthbuk-compose.sh up -d
./healthbuk-compose.sh exec -T backend bench --site frontend migrate
./healthbuk-compose.sh exec -T backend bash -lc 'export PATH=$(ls -d /home/frappe/.nvm/versions/node/*/bin | tail -1):$PATH; bench build --app erpnext'
./healthbuk-compose.sh restart backend queue-long queue-short scheduler frontend
./healthbuk-compose.sh exec -T backend bench --site frontend clear-cache
```

`deploy.sh` refuses to run with tracked local changes, updates with fast-forward only, and supports `SITE`, `DEPLOY_BRANCH`, `SKIP_MIGRATE=1`, and `SKIP_BUILD=1`.

**Never run `docker compose ... down -v`** - it deletes the volumes with the site and database.

## 11. Notes and troubleshooting

- **Fedora / RHEL / SELinux**: add `:z` to the bind mount in `compose.local.yml`
  (`.../healthy-erp:/home/frappe/frappe-bench/apps/erpnext:z`) or relax SELinux for the mount.
- **Dashboard 500 / `SessionBootFailed` / `column "is_platform_facility" does not exist`**:
  the site schema is older than the mounted code. Run
  `./healthbuk-compose.sh exec -T backend bench --site frontend migrate` (section 10).
- **`migrate` fails with `InFailedSqlTransaction`**: a patch failed mid-transaction -
  Postgres aborts the whole transaction on any failed statement. The failing patch is named
  in `./healthbuk-compose.sh logs backend`; fix it and re-run migrate - already-applied
  patches are skipped, so it resumes where it stopped.
- **`Invalid expression set in filter ...` toasts, unstyled desk, or 404 on
  `erpnext.bundle.*.js`**: the mounted repo's frontend assets were never built (or
  `sites/assets/assets.json` has stale hashes from the image). Run the build step of
  section 10 (`bench build --app erpnext`), then restart the frontend and clear the cache.
- **Permission errors in the `sites` volume**: containers run as uid 1000 (`frappe`). If the mounted
  repo is not readable by others, `chmod -R a+r` it.
- **Backend logs a database connection error**: `./healthbuk-compose.sh ps` - `db` must be running
  and healthy. Containers started with a plain `docker run` are not on the stack network and
  cannot reach `db`; remove them.
- **`create-site` "succeeded" but the site is broken**: the override makes it fail loudly. Check
  `./healthbuk-compose.sh logs create-site`, fix, and run `up -d` again.
- **502 Bad Gateway after a restart**: nginx cached the backend container's old IP. Run
  `./healthbuk-refresh.sh --fast` (restarts `frontend` too) or
  `./healthbuk-compose.sh restart frontend`.
- **Port already in use**: change `HEALTHBUK_PORT` in `.env` and `./healthbuk-compose.sh up -d frontend`.
- **Everything broken, start over**: `./healthbuk-compose.sh down`, then
  `docker volume rm frappe_docker_sites frappe_docker_db-data`, then `./healthbuk-compose.sh up -d`
  (deletes all ERP data - restore from `backups` instead when possible).
