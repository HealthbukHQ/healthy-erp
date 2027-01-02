# Verification

Run these before you mark the sync ready. Run the static checks on the working tree, then the runtime checks on a running stack.

Local stack site: `frontend`. Compose wrapper: `deployment/cashbuk-compose.sh` (bash; on Windows run it from WSL or Git Bash). Backend service: `backend`. Bench path inside the container: `/home/frappe/frappe-bench`.

Native production stack (see `deployment/native/MULTITENANT-PRODUCTION.md`) is one bench with multiple sites (site name = hostname, one Postgres DB per site). Its equivalent commands run from the bench as the `frappe` user: `bench --site all migrate`, `bench build --app erpnext`, `bench --site all clear-cache`, `sudo supervisorctl restart all`. Create new client sites with `deployment/native/new-site.sh <fqdn>`. Use `bench --site <hostname> run-tests ...` when testing a specific production site.

## 1. Static checks (working tree)

```bash
git diff --check
git diff --cached --check

# Python touched by the merge (ruff line length 110 is set in pyproject.toml)
ruff check <changed-python-files>
ruff format --check <changed-python-files>
python -m py_compile <changed-python-files>

# JSON (DocType JSON, company.json, desktop icons, package json)
python -m json.tool <changed-json-file> > /dev/null

# JavaScript
node --check <changed-js-files>

# Postgres compatibility for any changed Python query
python .github/helper/postgres_compat.py <changed-python-files>
```

Then review the whole diff for CashBuk regressions:

```bash
git diff --stat <target>...HEAD
```

Search the final diff for reintroduced HealthBuk tenancy, which must not appear:

```bash
git grep -n -E "healthbuk_tenancy|healthbuk_modules|healthbuk_doctype_registry|healthbuk_install|healthbuk_integration|FACILITY_ROLE_CEILING|Facility Admin|HealthBuk Superadmin" HEAD -- erpnext
```

Any hit in a file that upstream did not touch is a regression. Investigate before you continue.

Re-run the marker preflight against the working tree to confirm nothing was un-branded. Compare the branding values and endpoints with the `MARKERS` list in `scripts/upstream_delta.py`:

```bash
git grep -n -E 'app_title = "CashBuk"|cashbuk-splash.css|apply_cashbuk_branding|get_logged_in_identity|get_lookups|ensure_bill_type_fields|healthbuk_bill_type|hb-auth-page' -- erpnext/hooks.py erpnext/setup/install.py erpnext/healthbuk_erp_api.py erpnext/cashbuk_setup.py erpnext/www/login.py
```

## 2. Patches and schema

If `patches.txt`, any patch file, a DocType JSON, or `hooks.py` changed:

```bash
bash deployment/cashbuk-compose.sh exec -T backend bench --site frontend migrate
```

Check that `patches.txt` only gained lines at the end and that no applied patch was edited:

```bash
git diff <target>...HEAD -- erpnext/patches.txt
git diff <target>...HEAD -- erpnext/patches/
```

A patch that appears in the diff as modified, and was already listed in `patches.txt` on the target, is a violation. Restore it and add a new patch instead.

For HealthManager sync changes, also confirm:

- `healthbuk_bill_type` exists as a `Select` on `Sales Invoice` and `Purchase Invoice` with the hardcoded HealthManager bill type options.
- Existing synced invoices have `healthbuk_bill_type` backfilled (patch `erpnext.patches.v17_0.backfill_cashbuk_bill_type`).

## 3. Assets and frontend

If any JS, CSS, or template under `erpnext/public/` or `erpnext/www/` changed, or if `public/dist` must be refreshed:

```bash
bash deployment/cashbuk-compose.sh exec -T backend bash -lc 'export PATH=$(ls -d /home/frappe/.nvm/versions/node/*/bin | tail -1):$PATH; cd /home/frappe/frappe-bench && bench build --app erpnext'
bash deployment/cashbuk-compose.sh exec -T backend bench --site frontend clear-cache
```

Restore incidental lockfile churn unless dependencies changed on purpose:

```bash
git checkout -- islands/yarn.lock
```

Do not commit `erpnext/public/dist/*` from a hand merge. If a build changed it, decide whether the bundle belongs in the commit, following the repo's existing convention for that directory.

## 4. Cache and restart

Python hooks, boot, install, whitelisted methods, and Company/User logic need a cache clear and a restart:

```bash
bash deployment/cashbuk-compose.sh exec -T backend bench --site frontend clear-cache
bash deployment/cashbuk-compose.sh exec -T backend bench --site frontend execute frappe.cache.delete_key --args "['bootinfo']"
bash deployment/cashbuk-refresh.sh --fast
```

`cashbuk-refresh.sh --fast` restarts the app containers and clears the cache. Use the full `cashbuk-refresh.sh` when services or the compose file changed.

## 5. Tests

Run the CashBuk integration tests and any targeted test for the upstream feature you merged:

```bash
bash deployment/cashbuk-compose.sh exec -T backend bench --site frontend run-tests --module erpnext.tests.test_cashbuk_erp_setup
bash deployment/cashbuk-compose.sh exec -T backend bench --site frontend run-tests --module <changed-upstream-test-module>
```

Run one targeted test with `--test <name>` while you debug. Run the full module before you open the PR. Add a test for any new Python behaviour you changed (AGENTS.md: ledger changes and bug fixes need one).

## 6. Runtime smoke (running site)

Check each item on a fresh browser session. Use the `browser-automation` skill to capture console errors, failed requests and a screenshot if you want an automated pass.

- `/login` loads with the CashBuk logo, favicon and auth styling. The body has class `hb-auth-page`.
- `/update-password` and `/complete-signup` load without a 404 or a broken layout. `/switch-account` loads when logged in.
- `/desk/home` loads. The title says CashBuk. The splash and version script load without errors.
- Assets return 200, including `/assets/erpnext/images/cashbuk-logo.png?v=cashbuk1`, `/assets/erpnext/images/cashbuk-favicon.png?v=cashbuk1`, `/assets/erpnext/css/cashbuk-splash.css`, and `/assets/erpnext/js/cashbuk_version.js`.
- The setup wizard shows CashBuk wording ("Let's set up CashBuk for your facility."). The CashBuk defaults step appears.
- The footer and email footer say CashBuk. Sent email (if tested) shows the CashBuk brand image.
- Console shows no errors from CashBuk files and no failed network requests for `/assets/erpnext/*`.

## 7. HealthManager contract (token auth)

Use an integration API key and secret from `get_integration_credentials` (Administrator or System Manager only). Never paste these into chat, commits or logs.

```bash
# Identity (GET or POST)
curl -s -H "Authorization: token <api_key>:<api_secret>" \
  "https://<host>/api/method/erpnext.healthbuk_erp_api.get_logged_in_identity"

# Lookups: must return the service items, modes of payment accounts, Cash Patient and Refund Vendor
curl -s -H "Authorization: token <api_key>:<api_secret>" \
  "https://<host>/api/method/erpnext.healthbuk_erp_api.get_lookups?company=<facility>"
```

Expected: identity returns the integration user and facility; lookups return service items, modes of payment accounts, `Cash Patient` and the refund vendor for the facility.

Confirm idempotency: call one `create_*` endpoint twice with the same `integration_id`. The second call returns the existing document and creates nothing new.

Also confirm:

- `create_branch` / `find_document` work for a `Branch` `integration_id` (Branch has no `company` field).
- Sales/Purchase invoice create/find responses include `bill_type`, and the field is filterable in list views.
- Company Integration tab shows/copies/regenerates credentials without reloading the form.

## 8. Final checks before the PR

- `git status` is clean apart from intended files. No `.env`, tokens, logs, compiled assets or local debug files.
- `git log --merges -1` shows the `--no-ff` upstream merge commit. Adaptation fixes are separate commits.
- The PR targets the chosen target branch (`main-app` by default), not `main`.
- The PR body lists: upstream range (`merge-base..source`), conflicts resolved, CashBuk files re-applied, migrations added, tests run.
