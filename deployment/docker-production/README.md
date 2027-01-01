# Docker production deployment

This folder deploys CashBuk ERP on a server with Docker, using the frappe_docker stack. Every customer facility is one site, routed by hostname (Frappe DNS multitenancy). All sites share one bench and one image.

The bare-metal path in `deployment/native/` is still supported. Pick one per server. Do not run both against the same domain.

> **Status: draft.** The scripts follow the upstream frappe_docker layout. The items in [section 9](#9-verify-on-staging-before-production) have not been tested on a server. Run them on a staging server first.

## Files

| File | Purpose |
| --- | --- |
| `compose.sh` | Runs `docker compose` with the full file list in the right order |
| `compose.prod.yml` | Runs the built image. No source mounts, no dev ports |
| `deploy.sh` | Pulls the branch, builds the image, starts the stack, migrates every site |
| `../compose.postgres.yml` | Postgres settings on top of the upstream files (shared with local dev) |
| `../../.github/workflows/deploy-docker.yml` | Manual GitHub workflow that runs `deploy.sh` over SSH |

## Why not the local stack

`deployment/compose.local.yml` is for development only. It differs from production in three ways, so do not reuse it on a server:

- It bind-mounts the source checkout (`CASHBUK_APP_PATH`) into the containers. Production runs code baked into an image.
- It uses `frappe/erpnext:develop`, which moves. Production builds an image from a known commit.
- It publishes a single port (`CASHBUK_PORT`) and has no TLS or hostname routing.

## 1. Server prerequisites

- Ubuntu Server 24.04 LTS, 64-bit.
- 4 vCPU and 8 GB RAM minimum for a small number of facilities. Size up with the site count.
- 40 GB disk minimum. Database and site files grow with usage.
- Inbound: TCP 22 (SSH, your IP only), TCP 80 and 443 (public).
- Public DNS for your domain, pointing to the server.

Install Docker Engine and the compose plugin:

```bash
curl -fsSL https://get.docker.com | sudo sh
sudo usermod -aG docker "$USER"
```

Log out and back in, then check with `docker compose version`.

## 2. Get the code and frappe_docker

```bash
sudo mkdir -p /opt/cashbuk && sudo chown "$USER" /opt/cashbuk
cd /opt/cashbuk
git clone https://github.com/HealthbukHQ/healthy-erp.git healthy-erp
git clone --depth 1 https://github.com/frappe/frappe_docker.git frappe_docker
cd healthy-erp && git switch main-app
```

`deploy.sh` expects `frappe_docker` next to `healthy-erp`, or at `FRAPPE_DOCKER_DIR`.

## 3. Environment file

Create `/opt/cashbuk/frappe_docker/.env` on the server. Never commit it.

```bash
CASHBUK_IMAGE=cashbuk/erp
# CASHBUK_TAG is written by deploy.sh

DB_PASSWORD=<strong random password>
POSTGRES_PASSWORD=<same value as DB_PASSWORD>

# Every hostname that serves a facility. See section 9 for the syntax check.
SITES_RULE=HostRegexp(`^[a-z0-9-]+\.cashbuk\.com$`)

LETSENCRYPT_EMAIL=ops@cashbuk.com
```

`SITES_RULE` is a Traefik v3 rule. A wildcard `HostRegexp` means a new subdomain needs no proxy change. Customers with their own domain need that domain added to `SITES_RULE`, then the proxy recreated (section 6).

## 4. Compose files

`compose.sh` loads these, in this order:

| File | Source | Purpose |
| --- | --- | --- |
| `compose.yaml` | frappe_docker | Base services |
| `overrides/compose.redis.yaml` | frappe_docker | Redis |
| `overrides/compose.postgres.yaml` | frappe_docker | Postgres instead of MariaDB |
| `overrides/compose.proxy.yaml` | frappe_docker | Traefik |
| `overrides/compose.https.yaml` | frappe_docker | Let's Encrypt TLS |
| `deployment/compose.postgres.yml` | this repo | CashBuk Postgres settings |
| `deployment/docker-production/compose.prod.yml` | this repo | Built image, no source mounts |

The override file names have changed between frappe_docker releases. If `compose.sh` fails on a missing file, compare with the cloned repo.

## 5. Build, start, and deploy

Use the deploy script. It does everything for one commit:

```bash
cd /opt/cashbuk/healthy-erp
bash deployment/docker-production/deploy.sh main-app
```

What it does:

1. Refuses to run with tracked local changes.
2. Fetches `origin/main-app` and fast-forwards to it.
3. Checks that the remote branch still points at the same commit.
4. Builds `cashbuk/erp:<short sha>` from `frappe_docker/images/layered/Containerfile`. The build clones the branch from GitHub, so push before you deploy.
5. Writes `CASHBUK_TAG` into `frappe_docker/.env` and runs `compose.sh up -d`.
6. Waits for the backend to answer on port 8000.
7. Runs `bench migrate` and `clear-cache` on every site. It runs all sites, then reports any failures together.

Check the stack:

```bash
bash deployment/docker-production/compose.sh ps
```

Rollback: set `CASHBUK_TAG` in `frappe_docker/.env` to the previous short sha, then run `compose.sh up -d`. Migrations are not reversed, so check the sites after a rollback.

## 6. Create a facility site

Each facility is one site named by its hostname. Run this once per facility:

```bash
bash deployment/docker-production/compose.sh exec backend bench new-site clinic1.cashbuk.com \
  --db-type postgres \
  --db-root-username postgres \
  --db-root-password "$DB_PASSWORD" \
  --admin-password "<per-site admin password>" \
  --install-app erpnext
```

Then apply the CashBuk setup step for the site. The local stack runs `cashbuk_setup.py` through `deployment/cashbuk-refresh.sh`. Check that script for the exact command, and run it with `--site clinic1.cashbuk.com`.

Record the admin password in your password manager, not in the repo.

For a customer with their own domain:

1. Add an A record for the domain to the server IP.
2. Add the domain to `SITES_RULE` in `frappe_docker/.env`.
3. Recreate the proxy: `bash deployment/docker-production/compose.sh up -d frontend`.
4. Run `bench new-site` for the domain as above.

## 7. Deploy from GitHub

1. In GitHub, create the `production` environment under **Settings → Environments**. Add the secrets listed in `deployment/native/README.md`, section 5: `AWS_HOST`, `AWS_USER`, `AWS_SSH_KEY`, and optionally `AWS_PORT` and `DEPLOY_PATH`.
2. Go to **Actions → Deploy to Docker production → Run workflow**, then pick a branch (default `main-app`).

The workflow runs `deploy.sh` on the server over SSH. It does not deploy on push. The bare-metal workflow (`deploy-aws.yml`) deploys on push to `main-app`, so do not point both at the same server.

## 8. Verify on staging before production

These points are not verified yet. Check each one on a staging server before the first production deploy:

- `SITES_RULE` with `HostRegexp` routes two different hostnames to the right site.
- The TLS certificate is issued for a new subdomain without a proxy change.
- `deploy.sh` reports a failing site and still migrates the others.
- The backend ping in `deploy.sh` works. It runs `python` inside the backend container, so confirm that `python` is on the path there.
- The Postgres override (`deployment/compose.postgres.yml`) still applies to the current frappe_docker files.
- The image build uses the right Containerfile path and build args.
- `curl -I https://clinic1.cashbuk.com/api/method/ping` returns 200 with a valid certificate.

## 9. Open items

- The build clones the branch from GitHub, not the checked-out commit. `deploy.sh` checks that the remote head matches before it builds, but a push during the build can still slip through. A strict fix is building from a local copy.
- No onboarding script yet. Creating a facility is the manual steps in section 6.
- This guide assumes one host. Multiple servers need a host list in the workflow.
