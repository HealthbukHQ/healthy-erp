# Verification

Adapt site name, bench path, and container name to the environment before running commands.

- **Native/WSL bench (local setup):** bench `/path/to/frappe-bench`, site `frontend`, app source mounted at that bench's `apps/erpnext` (this repo). Run `bench` commands from the bench directory.
- **Native production (Ubuntu/AWS):** bench `/opt/healthbuk/frappe-bench`, site `frontend`, run as `frappe` user; restart via `sudo supervisorctl restart all && sudo systemctl reload nginx` (or `deployment/native/deploy.sh`).
- **Docker (legacy local):** site `frontend`, container `frappe_docker-backend-1`.

## Static checks

```bash
git diff --check

# Validate changed Python
python -m py_compile <changed-python-files>

# Validate changed JSON
python -c "import json,sys; [json.load(open(p, encoding='utf-8')) for p in sys.argv[1:]]" <changed-json-files>

# Validate changed JavaScript
node --check <changed-js-files>
```

The architecture classification invariant lives in the tenancy tests; run it explicitly:

```bash
# Native / WSL
cd /path/to/frappe-bench
bench --site frontend run-tests --module erpnext.tests.test_healthbuk_tenancy --test test_every_installed_doctype_is_classified

# Docker
docker exec frappe_docker-backend-1 bash -lc "cd /home/frappe/frappe-bench && bench --site frontend run-tests --module erpnext.tests.test_healthbuk_tenancy --test test_every_installed_doctype_is_classified"
```

## Migrate and test

If schema, documents, hooks, fixtures, or patches changed:

```bash
# Native / WSL
cd /path/to/frappe-bench
bench --site frontend migrate

# Docker
docker exec frappe_docker-backend-1 bash -lc "cd /home/frappe/frappe-bench && bench --site frontend migrate"
```

Core HealthBuk tests:

```bash
# Native / WSL
cd /path/to/frappe-bench
bench --site frontend run-tests --module erpnext.tests.test_healthbuk_tenancy
bench --site frontend run-tests --module erpnext.tests.test_healthbuk_deployment

# Docker
docker exec frappe_docker-backend-1 bash -lc "cd /home/frappe/frappe-bench && bench --site frontend run-tests --module erpnext.tests.test_healthbuk_tenancy"
docker exec frappe_docker-backend-1 bash -lc "cd /home/frappe/frappe-bench && bench --site frontend run-tests --module erpnext.tests.test_healthbuk_deployment"
```

Targeted upstream tests for changed DocTypes/features:

```bash
bench --site frontend run-tests --module <changed-test-module>
```

Optional heavier checks:
- run PostgreSQL compatibility precommit check if available:
  `python .github/helper/postgres_compat.py <changed-python-files>`
- run broader ERPNext test subsets for affected modules
- verify no unintended changes to `islands/yarn.lock`

## Frontend changes

If bundled JS/CSS changed:

```bash
# Native / WSL
cd /path/to/frappe-bench
bench build --app erpnext

# Docker
docker exec frappe_docker-backend-1 bash -lc 'export PATH=/home/frappe/.nvm/versions/node/v24.24.0/bin:$PATH; cd /home/frappe/frappe-bench && bench build --app erpnext'
```

Restore incidental lockfile changes if dependency versions did not intentionally change:

```bash
git checkout -- islands/yarn.lock
```

## Cache and service restart

Python hook/boot/server/permission changes require restarting backend and workers, plus clearing caches:

```bash
# Native / WSL (bench running in tmux `bench`)
cd /path/to/frappe-bench
bench --site frontend clear-cache
bench --site frontend execute frappe.cache.delete_key --args "['bootinfo']"
tmux kill-session -t bench && tmux new-session -d -s bench -c /path/to/frappe-bench 'bench start'

# Native production
cd /opt/healthbuk/frappe-bench
bench --site frontend clear-cache
bench --site frontend execute frappe.cache.delete_key --args "['bootinfo']"
sudo supervisorctl restart all && sudo systemctl reload nginx

# Docker
docker restart frappe_docker-backend-1 frappe_docker-queue-short-1 frappe_docker-queue-long-1 frappe_docker-scheduler-1
docker exec frappe_docker-backend-1 bash -lc "cd /home/frappe/frappe-bench && bench --site frontend clear-cache && bench --site frontend execute frappe.cache.delete_key --args \"['bootinfo']\""
```

Hard-refresh browser after deployment (`Ctrl+Shift+R`).

## Manual smoke checklist

When UI/menu/permissions changed:
- log in as HealthBuk superadmin: all menus available, create facility works with admin assignment/password
- log in as Facility Admin:
  - Setup sidebar shows only facility-admin items
  - enabled module workspace shows the same ERPNext links as superadmin (except platform-only Setup links); disabled module shells and links are hidden and blocked by URL/API
  - business documents (e.g. Sales Invoice, Journal Entry) create/submit using standard ERPNext role permissions
  - facility-owned Setup records (Finance Book, Payment Terms Template, Cheque Print Template, ...) save for own facility and are isolated from other facilities
  - Fiscal Year and Mode of Payment are facility-owned through their existing `companies` / `accounts` child tables; empty-row platform defaults are read-only; another facility's scoped records are hidden
  - CRM/Support/Subcontracting DocTypes and base-module reports/pages (for example `Audit System Hooks`, `permission-manager`) are blocked by URL/API/list; only Desk shell pages (`dashboard-view`, `desktop`, `notifications`, `profile`, `search`) and `Home` stay open
  - Organization Branch/Department/Designation/Holiday List load and save for own facility
  - Authorization Rule/Email Digest/templates/Transaction Deletion Record load without platform errors
  - shared setup links are absent from module sidebars
  - no System/Users/platform workspaces visible
  - Users list scoped to facility; creating staff users grants company permission
  - list views load (QUERY endpoints work)
- log in as Facility User:
  - no Setup/Users/System menus
  - lands in enabled business module workspace
  - cannot access facility admin setup/API directly
- confirm Platform facility is hidden from facility users
- confirm core Pages/Reports/Dashboards load as expected

## Commit checks

- inspect `git status` and `git diff --stat`
- ensure no secrets, `.env`, tokens, logs, compiled assets, or debug files committed
- ensure `bootinfo`/modules caches are not stale in a running container
- PR target must be `main`
