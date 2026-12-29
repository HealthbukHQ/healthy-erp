# HealthBuk ERP - local deployment

This folder holds the deployment configuration for the HealthBuk ERP stack.
It is the only place where you configure it - `frappe_docker` stays an unmodified upstream clone.

## How it fits together

```text
healthbuk/
    healthy-erp/            <- this repo (ERPNext fork)
        deployment/         <- THIS folder: config, scripts, docs
    frappe_docker/          <- upstream clone (https://github.com/frappe/frappe_docker)
                               setup.ps1 / setup.sh clones it automatically if missing
```

At runtime, `docker compose` combines two files:

- `frappe_docker/pwd.yml` - the upstream stack definition (nginx, gunicorn, workers, MariaDB, Redis)
- `deployment/compose.local.yml` - your overrides (v17 image, code mount, port, restart policy)

Settings are in `deployment/.env` (created from `.env.example`, git-ignored):

| Setting | Meaning |
| --- | --- |
| `HEALTHBUK_PORT` | Port the ERP is served on (default 8080) |
| `HEALTHBUK_DEPLOYMENT_MODE` | `cloud` for the shared HealthBuk platform, `self_hosted` for a single-tenant hospital installation (default `cloud`) |
| `HEALTHBUK_APP_PATH` | Where the `healthy-erp` checkout is |
| `FRAPPE_DOCKER_DIR` | Where the `frappe_docker` checkout is (optional, has a default) |

## Deployment modes

The same codebase runs both deployment types:

- **`cloud`** - the shared HealthBuk platform. The superadmin manages many
  Facilities (ERPNext Companies) from one site.
- **`self_hosted`** - a single-tenant installation for one hospital. The
  installation is limited to one Facility, and the local administrator manages
  that instance.

Set it in `deployment/.env`:

```dotenv
HEALTHBUK_DEPLOYMENT_MODE=cloud
```

For a hospital's own installation use:

```dotenv
HEALTHBUK_DEPLOYMENT_MODE=self_hosted
```

The compose override passes that value to the backend, queue workers and
scheduler as `HEALTHBUK_DEPLOYMENT_MODE`. You can also set it directly on a bench:

```bash
bench --site frontend set-config healthbuk_deployment_mode self_hosted
```

The site config wins over the environment variable.

Single-tenant enforcement is server-side: in `self_hosted` mode a second
Facility/Company cannot be created, and the Facility list hides the create
button. Licence-key enforcement is not implemented yet; see
`erpnext/healthbuk.py` for the hook point.

## Files

| File | Purpose |
| --- | --- |
| `setup.ps1` / `setup.sh` | One-time setup: create `.env`, clone `frappe_docker` if missing, start |
| `healthbuk-up.ps1` | Start / resume the stack (starts Docker Desktop if needed) |
| `healthbuk-down.ps1` | Stop the stack (data is kept) |
| `healthbuk-status.ps1` | Show container status |
| `healthbuk-restart.ps1` | Reload app + frontend containers after Python edits |
| `healthbuk-migrate.ps1` | Run DB migrations after pulling code / DocType changes |
| `healthbuk-refresh.ps1` / `.sh` | One-command apply changes: restart, migrate, clear cache (`-Fast` / `--fast` skips migrate) |
| `deploy.sh` | Docker server deploy from GitHub: pull branch, migrate, build, restart, health-check |
| `native/` | Native non-Docker Ubuntu/AWS setup, deploy, refresh, backup scripts and guide |
| `healthbuk-build.ps1` | Rebuild JS/CSS assets |
| `healthbuk-backup.ps1` / `.sh` | Backup site + files |
| `healthbuk-set-url.ps1` | Set URL + port, update hosts file, open the firewall |
| `healthbuk-autostart.ps1` | Start the stack automatically at Windows logon |
| `healthbuk-compose.sh` | Linux wrapper for `docker compose` (equivalent of the .ps1 scripts) |
| `INSTALLATION-WINDOWS.md` | Step-by-step install on Windows |
| `INSTALLATION-LINUX.md` | Step-by-step install on Linux |

## Start / stop (Windows)

```powershell
cd D:\healthbuk\healthy-erp\deployment
.\setup.ps1            # first time only
.\healthbuk-up.ps1     # after that - safe to run any time
.\healthbuk-status.ps1
.\healthbuk-down.ps1   # stop, data kept
```

After a PC restart: start Docker Desktop and run `.\healthbuk-up.ps1`
(containers are `restart: unless-stopped`, so they may already be back).
To make it automatic: `.\healthbuk-autostart.ps1 -Enable`.

**Never run `docker compose ... down -v`** - the `-v` deletes the volumes with your site and database.

## Development loop (your fork is mounted live)

The `healthy-erp` checkout is mounted over the erpnext app inside the containers.
Whatever branch is checked out is what the site runs - no rebuild needed.
`node_modules` (and `banking`/`islands` node_modules) live in Docker volumes instead of on the
Windows folder, so JS builds stay fast and never write into your repo.

```powershell
cd C:\Users\MatrixMe\Desktop\healthbuk\healthy-erp
git switch my-branch        # the containers follow whatever is checked out

# after editing, from deployment\:
.\healthbuk-refresh.ps1 -Fast  # .py changes (restart app + frontend, clear cache)
.\healthbuk-refresh.ps1        # .py + custom fields/patches (also runs migrate)
.\healthbuk-build.ps1          # .js / .css / .scss changes (then Ctrl+Shift+R in browser)
.\healthbuk-migrate.ps1        # migrate only, after pulling code / DocType changes
```

The backend runs Gunicorn without auto-reload, so Python edits need a restart.
`healthbuk-refresh.ps1` (and `healthbuk-restart.ps1`) also restart `frontend` so nginx
re-resolves the backend container's IP.

Useful logs:

```powershell
docker logs -f frappe_docker-backend-1
docker exec frappe_docker-backend-1 tail -f /home/frappe/frappe-bench/logs/backend.log
```

Do not edit files inside the container - they are hidden by the mount anyway. Edit in the repo.

## How changes reach "the hosted server"

Right now the hosted server **is this machine**: the stack serves your mounted code, so what you see
in the browser is exactly your branch.

When you later get a real server, the same branch should be what runs there:

1. Commit and push your branch: `git push origin my-branch`
2. On the server: `git fetch && git switch my-branch` in its `healthy-erp` checkout
   (or build an image from the branch and pull it)
3. Run migrate + build there and restart its containers

Keep `upstream` (frappe/erpnext) rebased in regularly: `git fetch upstream && git rebase upstream/develop`.

## GitHub Actions deploy (AWS)

`.github/workflows/deploy-aws.yml` deploys the **native non-Docker** stack on pushes to `main` (and can be run manually for any branch). It SSHes into the AWS server, updates the checkout, and runs `deployment/native/deploy.sh`. See `deployment/native/README.md` for instance creation and first-time setup.

Add these repository secrets in GitHub:

| Secret | Required | Meaning |
| --- | --- | --- |
| `AWS_HOST` | yes | Server hostname or IP |
| `AWS_USER` | yes | SSH user |
| `AWS_SSH_KEY` | yes | Private key for that user |
| `AWS_PORT` | no | SSH port (default `22`) |
| `DEPLOY_PATH` | no | Repo checkout path on the server (default `/opt/healthbuk/healthy-erp`) |

The workflow expects the server to be set up with `deployment/native/provision.sh` and `deployment/native/setup.sh`, and `AWS_USER` should be `frappe`.

Run it manually with: **Actions → Deploy to AWS → Run workflow**.

## Backups

```powershell
.\healthbuk-backup.ps1
```

Creates a DB + files backup in the site and copies it to `deployment\backups`.
Restore later with:

```powershell
docker exec frappe_docker-backend-1 bench --site frontend restore --mariadb-root-password admin <backup-file>
```

## Troubleshooting

- **502 Bad Gateway after a restart**: nginx cached the old backend container IP. Restart
  `frontend` (`.\healthbuk-refresh.ps1 -Fast` or `docker compose ... restart frontend`); the
  restart/refresh scripts already do this.
- **Backend shows a database connection error**: `.\healthbuk-status.ps1` - the `db` container must be up.
  Containers started with plain `docker run` are not on the stack network and can never reach `db`; remove them.
- **Site creation problems**: check `docker compose ... logs create-site`. The override makes it fail
  loudly, and `up` retries as long as the site folder does not exist.
- **A volume was deleted / site is broken**: `.\healthbuk-down.ps1`, then
  `docker volume rm frappe_docker_sites frappe_docker_db-data`, then `.\healthbuk-up.ps1`
  (this deletes all ERP data - restore from `backups` instead when possible).
