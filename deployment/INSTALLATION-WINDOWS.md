# Installing HealthBuk ERP on Windows

Target: a Windows 10/11 PC that hosts the ERP for a client (offline / LAN is supported).
Follow the steps in this order. All commands run from `healthy-erp\deployment`.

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
| `db` | MariaDB 11.8 - the database |
| `redis-cache` / `redis-queue` | caches and job queue |

The site inside is called `frontend`. The ERPNext code comes from this `healthy-erp` repo and is
mounted into the containers, so whatever branch is checked out is what runs.

## 1. Prerequisites

- Windows 10/11 (64-bit), virtualization enabled in the BIOS
- 8 GB RAM minimum, **16 GB recommended** (the stack uses ~3-4 GB)
- 20 GB free disk space
- Internet access **once** to download the Docker images (unless you have an image archive, see step 4)
- Administrator rights on the PC

## 2. Install the tools

1. **Git for Windows** - <https://git-scm.com/download/win>
2. **Docker Desktop** - <https://www.docker.com/products/docker-desktop/>
   - Keep the **WSL 2** backend enabled during setup.
   - Restart the PC if the installer asks.
   - Open Docker Desktop once, accept the terms and wait until it says *Engine running*.
3. Check in PowerShell:

   ```powershell
   docker --version
   docker compose version
   git --version
   ```

## 3. Put the code in place

Recommended layout:

```text
D:\healthbuk\
    healthy-erp\          <- clone of your ERPNext fork (contains deployment\)
        deployment\       <- config, scripts, this guide
    frappe_docker\        <- upstream stack - setup.ps1 clones it for you if missing
```

```powershell
cd D:\healthbuk
git clone <your-healthy-erp-origin> healthy-erp
cd healthy-erp
git switch <the-branch-to-host>
cd deployment
```

If the folders are not side by side, create `.env` from `.env.example` and set
`FRAPPE_DOCKER_DIR` and `HEALTHBUK_APP_PATH`.

## 4. Offline install: load the Docker images

On a machine with internet access:

```powershell
docker pull frappe/erpnext:develop
docker pull mariadb:11.8
docker pull redis:6.2-alpine
docker save -o healthbuk-images.tar frappe/erpnext:develop mariadb:11.8 redis:6.2-alpine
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

It creates `.env`, clones `frappe_docker` next to `healthy-erp` if it is missing, and starts the
stack. The first start creates the site - it takes a few minutes. Watch it in a second PowerShell:

```powershell
docker logs -f frappe_docker-create-site-1
```

Wait for `Current Site set to frontend`. If it exits with an error instead, fix the cause and run
`.\healthbuk-up.ps1` again (site creation retries as long as the site folder does not exist).

Then open <http://localhost:8080>. Login: **Administrator / admin**.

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
| Update code | `git pull` in `healthy-erp`, then `.\healthbuk-migrate.ps1`, `.\healthbuk-build.ps1`, `.\healthbuk-restart.ps1` |

**Never run `docker compose ... down -v`** - it deletes the volumes with the site and database.

## 11. Troubleshooting

- **Backend logs a database connection error**: `.\healthbuk-status.ps1` - `db` must be running and
  healthy. Containers started with a plain `docker run` are not on the stack network and cannot
  reach `db`; remove them.
- **`create-site` "succeeded" but the site is broken**: the override makes it fail loudly now.
  Check `docker logs frappe_docker-create-site-1` and run `.\healthbuk-up.ps1` again after fixing.
- **Port already in use**: pick another port with `.\healthbuk-set-url.ps1 -Url healthbuk.local -Port 9090`.
- **Docker Desktop slow / out of memory**: raise the WSL memory limit in `%UserProfile%\.wslconfig`.
- **Everything broken, start over**: `.\healthbuk-down.ps1`, then
  `docker volume rm frappe_docker_sites frappe_docker_db-data`, then `.\healthbuk-up.ps1`
  (deletes all ERP data - restore from `backups` instead when possible).
