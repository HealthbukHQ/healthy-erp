# Installing HealthBuk ERP on Windows

Target: a Windows 10/11 PC that hosts the ERP for a client (offline / LAN is supported).
Follow the steps in this order. All commands run from `healthy-erp\deployment`.

**Git is not required on client machines.** The code is delivered as ZIP files; only the
developer machine needs git.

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

The site inside is called `frontend`. The ERPNext code comes from the `healthy-erp` folder and is
mounted into the containers, so the code in the ZIP is what runs.

### Deployment mode

Before starting, set the mode in `deployment\.env`:

```dotenv
HEALTHBUK_DEPLOYMENT_MODE=cloud
```

- `cloud` - shared HealthBuk platform, many facilities, superadmin.
- `self_hosted` - single-tenant installation for one hospital/facility.

For a hospital running its own copy, use `self_hosted`. Default is `cloud`.
You can also set it on the bench: `bench --site frontend set-config healthbuk_deployment_mode self_hosted`.

## 1. Prerequisites

- Windows 10/11 (64-bit), virtualization enabled in the BIOS
- 8 GB RAM minimum, **16 GB recommended** (the stack uses ~3-4 GB)
- 20 GB free disk space
- Administrator rights on the PC

## 2. Install Docker Desktop

1. Download and install **Docker Desktop** - <https://www.docker.com/products/docker-desktop/>
   - Keep the **WSL 2** backend enabled during setup.
   - Restart the PC if the installer asks.
   - Open Docker Desktop once, accept the terms and wait until it says *Engine running*.

Git for Windows (<https://git-scm.com/download/win>) is only needed on developer machines.

## 3. Unzip the code

You need two ZIP packages (or one combined package):

- **healthy-erp ZIP** - built from the release branch of `HealthbukHQ/healthy-erp`
  (GitHub: *Code > Download ZIP*, or a release artifact)
- **frappe_docker ZIP** - from <https://github.com/frappe/frappe_docker> (only if the client PC
  has no internet; otherwise `setup.ps1` downloads it automatically)

Recommended layout:

```text
D:\healthbuk\
    healthy-erp\          <- extracted from the healthy-erp ZIP
        deployment\       <- config, scripts, this guide
    frappe_docker\        <- extracted from the frappe_docker ZIP (or fetched by setup.ps1)
```

```powershell
# PowerShell built-in extraction, no tools needed:
Expand-Archive -Path D:\installers\healthy-erp.zip -DestinationPath D:\healthbuk
```

If the folders end up somewhere else, edit `HEALTHBUK_APP_PATH` / `FRAPPE_DOCKER_DIR` in
`deployment\.env` afterwards (setup creates it, or copy `.env.example`).

## 4. Offline install: load the Docker images

On a machine with internet access:

```powershell
docker pull frappe/erpnext:develop
docker pull postgres:15.17
docker pull redis:6.2-alpine
docker save -o healthbuk-images.tar frappe/erpnext:develop postgres:15.17 redis:6.2-alpine
```

Copy `healthbuk-images.tar` to the client PC, then:

```powershell
docker load -i healthbuk-images.tar
```

Skip this step if the PC has internet - Docker downloads the images automatically.

## 5. First start

In `healthy-erp\deployment`:

```powershell
.\setup.ps1
```

It creates `.env`, sets up `frappe_docker` next to `healthy-erp` (git clone if git exists,
otherwise ZIP download - or uses the ZIP you extracted), and starts the stack.
The first start creates the site - it takes a few minutes. Watch it in a second PowerShell:

```powershell
docker logs -f frappe_docker-create-site-1
```

Wait for `Current Site set to frontend`. If it exits with an error instead, fix the cause and run
`.\healthbuk-up.ps1` again (site creation retries as long as the site folder does not exist).

Then open <http://localhost:8080>. Login: **Administrator / admin**.

The site is installed directly from the mounted `healthy-erp` code, so its schema, patches
and HealthBuk hooks are in place from the start. The mounted repo has no built frontend
assets, so run `.\healthbuk-refresh.ps1` (restart + migrate + clear cache) and
`.\healthbuk-build.ps1` **once after the first start**. Without `bench build` the erpnext bundle 404s and the desk
throws errors like `Invalid expression set in filter ...` on unstyled pages. If you instead
get a 500 on first login (`SessionBootFailed` / `column ... does not exist`), the site was
created without the mounted code - the same migrate step brings it in sync.

## 6. Secure and configure the site

1. Change the Administrator password immediately:
   *Settings > Users > Administrator > Change Password*.
2. Create the company (*Setup > Company*), users and roles the client needs.

## 7. Set the URL, port and firewall

Run once (asks for Administrator rights via UAC):

```powershell
.\healthbuk-set-url.ps1 -Url healthbuk.local -Port 8080
```

This:
- adds `127.0.0.1 healthbuk.local` to this PC's hosts file,
- saves the port in `.env` and republishes the stack on it,
- opens Windows Firewall for the port (so other PCs on the LAN can connect).

Access:
- this PC: <http://healthbuk.local:8080>
- other PCs on the LAN: `http://<server-ip>:8080` (the script prints the IP),
  or add `<server-ip> healthbuk.local` to their hosts file / router DNS for the friendly name.

## 8. Start automatically at Windows startup

```powershell
.\healthbuk-autostart.ps1 -Enable
```

Creates a scheduled task that runs at logon (1 minute delay), starts Docker Desktop if needed and
brings the stack up. Check or remove later:

```powershell
.\healthbuk-autostart.ps1          # status
.\healthbuk-autostart.ps1 -Disable
```

Keeping "Start Docker Desktop when you sign in" enabled in Docker Desktop settings is recommended too.

## 9. Backups

```powershell
.\healthbuk-backup.ps1
```

Writes a database + files backup into `deployment\backups`. For scheduled backups, add the same
command as a daily scheduled task and copy `backups` to an external disk.

## 10. Daily operation

| Task | Command |
| --- | --- |
| Start / resume | `.\healthbuk-up.ps1` |
| Stop (data kept) | `.\healthbuk-down.ps1` |
| Status | `.\healthbuk-status.ps1` |
| Backup | `.\healthbuk-backup.ps1` |
| Apply code changes | `.\healthbuk-refresh.ps1` (`-Fast` skips migrate) |
| Update to a new ZIP | see below |

Updating a client installation:

1. Back up: `.\healthbuk-backup.ps1`, and copy `deployment\.env` somewhere safe.
2. Stop the stack: `.\healthbuk-down.ps1`.
3. Extract the new ZIP over `healthy-erp` (**keep `deployment\.env`** - it is not part of the ZIP).
4. `.\healthbuk-refresh.ps1` and `.\healthbuk-build.ps1` (or just `.\healthbuk-up.ps1`).

**Never run `docker compose ... down -v`** - it deletes the volumes with the site and database.

## 11. Troubleshooting

- **Backend logs a database connection error**: `.\healthbuk-status.ps1` - `db` must be running and
  healthy. Containers started with a plain `docker run` are not on the stack network and cannot
  reach `db`; remove them.
- **`create-site` "succeeded" but the site is broken**: the override makes it fail loudly now.
  Check `docker logs frappe_docker-create-site-1` and run `.\healthbuk-up.ps1` again after fixing.
- **502 Bad Gateway after a restart**: nginx cached the backend container's old IP. Run
  `.\healthbuk-refresh.ps1 -Fast` (restarts `frontend` too) or restart the `frontend` container.
- **Port already in use**: pick another port with `.\healthbuk-set-url.ps1 -Url healthbuk.local -Port 9090`.
- **Dashboard 500 / `SessionBootFailed` / `column "is_platform_facility" does not exist`**:
  the site schema is older than the mounted code. Run `.\healthbuk-migrate.ps1` once.
- **`migrate` fails with `InFailedSqlTransaction`**: a patch failed mid-transaction - Postgres
  aborts the whole transaction on any failed statement. The failing patch is named in
  `docker logs frappe_docker-backend-1`; fix it and re-run migrate - already-applied patches
  are skipped, so it resumes where it stopped.
- **`Invalid expression set in filter ...` toasts, unstyled desk, or 404 on
  `erpnext.bundle.*.js`**: the mounted repo's frontend assets were never built (or
  `sites/assets/assets.json` has stale hashes from the image). Run `.\healthbuk-build.ps1`,
  then `.\healthbuk-restart.ps1`.
- **Docker Desktop slow / out of memory**: raise the WSL memory limit in `%UserProfile%\.wslconfig`.
- **Everything broken, start over**: `.\healthbuk-down.ps1`, then
  `docker volume rm frappe_docker_sites frappe_docker_db-data`, then `.\healthbuk-up.ps1`
  (deletes all ERP data - restore from `backups` instead when possible).
