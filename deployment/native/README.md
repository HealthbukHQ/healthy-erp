# Native (non-Docker) AWS deployment

This folder deploys CashBuk ERP directly on Ubuntu using Frappe Bench, PostgreSQL, Redis, nginx and supervisor. It does not use Docker.

## 1. Create the AWS EC2 instance

- **AMI:** Ubuntu Server 24.04 LTS (64-bit x86)
- **Instance type:** `t3.medium` (4 GB RAM) minimum for a small installation; a 4 GB swap file is created by `provision.sh`
- **Storage:** 30 GB gp3 EBS minimum
- **Key pair:** create or select an SSH key pair
- **Security group inbound rules:**
  - TCP `22` from your IP (SSH)
  - TCP `80` from `0.0.0.0/0` (HTTP)
  - TCP `443` from `0.0.0.0/0` (HTTPS, if using TLS later)
- **Public IPv4:** enable if the server needs direct access from the internet

SSH in as the default Ubuntu user:

```bash
ssh -i /path/to/key.pem ubuntu@<EC2_PUBLIC_IP>
```

## 2. Put the repository on the server

```bash
sudo mkdir -p /opt/cashbuk
sudo chown "$USER" /opt/cashbuk
cd /opt/cashbuk
git clone https://github.com/<<KEEP_CASHBUKHQ>>/healthy-erp.git healthy-erp
cd healthy-erp
git switch main
```

Use `git switch feat/cashbuk-facility-integration` if the native deployment files have not been merged into `main` yet.

If the repo is private, configure a GitHub deploy key or token for the server so `git fetch origin` works.

Optionally generate a dedicated SSH key for GitHub Actions now and copy the public key somewhere safe:

```bash
ssh-keygen -t ed25519 -f ~/cashbuk_deploy -C github-actions-cashbuk
cat ~/cashbuk_deploy.pub
```

## 3. Provision the server

Run as the Ubuntu sudo user:

```bash
cd /opt/cashbuk/healthy-erp
sudo DEPLOY_PUBLIC_KEY="$(cat ~/cashbuk_deploy.pub)" bash deployment/native/provision.sh
```

`provision.sh`:

- installs system packages, PostgreSQL, Redis, nginx, supervisor, Ansible and fail2ban
- creates a 4 GB swap file
- installs Node.js 24, Yarn, `uv`, Python 3.14 and `bench`
- creates the `frappe` user with sudo access
- configures PostgreSQL and Redis
- writes generated credentials to `/home/frappe/.cashbuk-native.env`
- adds `DEPLOY_PUBLIC_KEY` to `frappe`'s `authorized_keys`

Useful optional overrides when calling it:

```bash
sudo DB_ROOT_PASSWORD='...' ADMIN_PASSWORD='...' \
  CASHBUK_DEPLOYMENT_MODE=cloud \
  bash deployment/native/provision.sh
```

Use `CASHBUK_DEPLOYMENT_MODE=self_hosted` for a single-hospital installation.

## 4. Create the Frappe site

Switch to the `frappe` user and run setup:

```bash
sudo -iu frappe
bash /opt/cashbuk/healthy-erp/deployment/native/setup.sh
```

`setup.sh` creates `/opt/cashbuk/frappe-bench`, links `/opt/cashbuk/healthy-erp` as `apps/erpnext` (and `/opt/cashbuk/frappe` as a sibling for the islands build), creates the `frontend` site on PostgreSQL, installs ERPNext, builds assets, and configures nginx + supervisor. It also exports `FRAPPE_BENCH_PATH` and `FRAPPE_BENCH_ROOT` in `~/.bashrc` so later manual `bench build` commands use the correct bench path. Production uses the system `redis-server` service; supervisor runs the web, socketio, scheduler and worker processes.

`provision.sh` changes ownership of the checkout to `frappe`. Run `git pull` and deployment scripts as the `frappe` user, not `ubuntu`, to avoid Git's `dubious ownership` error and permission problems.

Check the generated credentials:

```bash
cat /home/frappe/.cashbuk-native.env
```

Open the server URL:

```text
http://<EC2_PUBLIC_IP>
```

Log in as `Administrator` using the generated `ADMIN_PASSWORD` from that file (not necessarily `admin`). On first login, complete the ERPNext setup wizard (company, country, currency, etc.) and change the Administrator password immediately.

## 5. Install GitHub Actions secrets

In **GitHub → Repository → Settings → Secrets and variables → Actions**, add:

| Secret | Required | Value |
| --- | --- | --- |
| `AWS_HOST` | Yes | EC2 public IP/DNS |
| `AWS_USER` | Yes | `frappe` |
| `AWS_SSH_KEY` | Yes | Private key contents matching `DEPLOY_PUBLIC_KEY` |
| `AWS_PORT` | No | SSH port, default `22` |
| `DEPLOY_PATH` | No | Repo path on server, default `/opt/cashbuk/healthy-erp` |

Test SSH as the deploy key user:

```bash
ssh -i ~/cashbuk_deploy frappe@<EC2_PUBLIC_IP> "cd /opt/cashbuk/healthy-erp && git status --short"
```

## 6. Deploy

The workflow `.github/workflows/deploy-aws.yml` runs on pushes to `main-app` and can also be run manually from **Actions → Deploy to AWS → Run workflow** (choose a branch). Jobs use the `production` GitHub environment: create it under **Settings → Environments** and add required reviewers so each deploy needs approval.

It SSHes to the server and runs `deployment/native/deploy.sh`, which:

1. refuses to deploy with tracked local changes
2. fetches and fast-forwards the selected branch
3. updates Python/Node dependencies
4. runs `bench migrate`
5. builds frontend assets
6. clears cache
7. restarts supervisor services and reloads nginx
8. checks `http://127.0.0.1/api/method/ping`

Manual deploy on the server:

```bash
sudo -iu frappe
bash /opt/cashbuk/healthy-erp/deployment/native/deploy.sh main
```

Fast restart/cache clear without pulling code:

```bash
sudo -iu frappe
bash /opt/cashbuk/healthy-erp/deployment/native/refresh.sh
```

## 7. Backups

```bash
sudo -iu frappe
bash /opt/cashbuk/healthy-erp/deployment/native/backup.sh
```

Daily cron example for the `frappe` user (`crontab -e`):

```cron
0 2 * * * /bin/bash /opt/cashbuk/healthy-erp/deployment/native/backup.sh >> /home/frappe/native-backup.log 2>&1
```

## 8. Operations and troubleshooting

```bash
# Service status
sudo supervisorctl status

# Restart services
sudo supervisorctl restart all
sudo systemctl reload nginx

# Backend / nginx logs
sudo tail -n 100 /var/log/nginx/error.log
sudo tail -n 100 /home/frappe/frappe-bench/logs/web.log
sudo tail -n 100 /home/frappe/frappe-bench/logs/worker.log

# Check site
cd /opt/cashbuk/frappe-bench
bench --site frontend clear-cache
bash /opt/cashbuk/healthy-erp/deployment/native/refresh.sh
```

Common fixes:

- **Migration failure:** inspect `/home/frappe/frappe-bench/logs/` and rerun `bash deployment/native/deploy.sh main`.
- **`fatal: detected dubious ownership` on `git pull`:** you are running Git as `ubuntu`; switch to `sudo -iu frappe` first. Do not add `safe.directory` for the normal deploy workflow.
- **`Cannot find package '@framework/ui'` during build:** the islands package expects `frappe` to be a sibling of the erpnext checkout. Rerun `setup.sh`/`deploy.sh` (they create `/opt/cashbuk/frappe -> /opt/cashbuk/frappe-bench/apps/frappe`), or create it manually and rebuild.
- **Leaflet or another `@framework/ui` dependency fails to resolve during the island build:** check whether an earlier failed install modified `islands/yarn.lock` (`git status --short`). The deployment scripts now install the banking/islands subprojects with `--frozen-lockfile`; restore the lock with `git checkout -- islands/yarn.lock`, remove `islands/node_modules`, and rerun `setup.sh`.
- **Supervisor shows `command=None` or Redis `BACKOFF` / missing config file:** run these as `frappe` in `/opt/cashbuk/frappe-bench`:
  ```bash
  bench setup supervisor --user frappe --yes --skip-redis
  sudo supervisorctl reread
  sudo supervisorctl update
  sudo supervisorctl restart all
  ```
  Then check `sudo supervisorctl status` and `systemctl status redis-server`.
- **Permission denied on deploy:** the SSH user must be `frappe` (or have write access to `/opt/cashbuk` and passwordless sudo to restart supervisor/nginx).
- **502 / nginx error:** `sudo systemctl reload nginx`, then `sudo supervisorctl restart all`.
- **Out of memory during build:** confirm swap is active with `swapon --show`; `t3.medium` is the practical minimum for native use.

Never delete `/opt/cashbuk/frappe-bench` or the PostgreSQL data directory unless you intend to lose the site data.
