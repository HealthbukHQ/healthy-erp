# Protected CashBuk files

Paths verified on `main-app`. These are the files an upstream ERPNext merge can overwrite or silently un-brand. `scripts/upstream_delta.py` flags the `PROTECTED` and `STOP-AND-ASK` subsets; keep both lists in sync when you add a file. Run the `cashbuk-upstream-sync-refresh` skill after new CashBuk files or heavy customizations land on `main-app`.

Some names differ from older notes. Use the names below, not the ones in the older HealthBuk skill:

| Expected name | Actual name on `main-app` |
| --- | --- |
| `erpnext/cashbuk_erp_setup.py` | `erpnext/cashbuk_setup.py` |
| `erpnext/cashbuk_erp_api.py` | `erpnext/healthbuk_erp_api.py` (keep the `healthbuk_` name: it is the HealthManager contract) |
| `erpnext/www/switch-account.html` / `switch_account.py` | `erpnext/www/switch-account.html` + `erpnext/www/switch_account.py` |
| `erpnext/www/update-password.*` | `erpnext/www/update-password.html` + `erpnext/www/update_password.py` |

Do not rename any of these during a sync. Renaming breaks routes, hooks and the HealthManager client.

## 1. Branding and hooks

### `erpnext/hooks.py`

Merge, never replace wholesale. These values must survive:

- `app_name = "erpnext"` stays. Display values are CashBuk:
  - `app_title = "CashBuk"`
  - `app_description` mentions CashBuk
  - `app_color = "#5b2c83"`
  - `app_logo_url = "/assets/erpnext/images/cashbuk-logo.png?v=cashbuk1"`
  - `app_home = "/desk/home"`
- `add_to_apps_screen`: CashBuk logo, title, route, and `setup_wizard_text` ("Let's set up CashBuk for your facility.")
- `app_include_js`: `/assets/erpnext/js/cashbuk_version.js`
- `app_include_css`: `/assets/erpnext/css/cashbuk-splash.css`
- `app_include_icons`
- `setup_wizard_complete = "erpnext.cashbuk_setup.after_setup_wizard"`
- `after_migrate` list: `erpnext.setup.install.apply_cashbuk_branding` and `erpnext.cashbuk_setup.after_migrate`
- `website_context`: favicon and `splash_image` point at `cashbuk-favicon.png?v=cashbuk1`
- `email_brand_image = "assets/erpnext/images/cashbuk-logo.png"`
- `default_mail_footer` says CashBuk
- `doc_events["Company"]["on_update"]` includes `erpnext.cashbuk_setup.on_company_update`
- `doc_events["*"]["validate"]` includes `erpnext.cashbuk_setup.validate_integration_id_uniqueness`
- `company_default_accounts` and `extend_bootinfo` lists: append, never collapse

Upstream hooks that are plain strings must become lists when you add a second entry. `get_hooks` normalises them, but keep the list form.

### `erpnext/setup/install.py`

- `apply_cashbuk_branding()` (around line 371) runs on `after_migrate`. Keep it and its call site. Do not let a merge drop it.
- Keep `after_install = "erpnext.setup.install.after_install"`.

### `erpnext/setup/doctype/company/company.js`

- Keeps the CashBuk Integration tab actions: copy public key, view secret, regenerate keys.
- Calls `erpnext.cashbuk_setup.get_integration_credentials` (admin/System Manager only).
- Must not reload the Company form when viewing credentials. Keep the "no `frappe.reload_doctype(..., force=True)` on credential view" behaviour intact.

## 2. Assets (must exist, or `/assets/...` returns 404)

- `erpnext/public/images/cashbuk-logo.png`
- `erpnext/public/images/cashbuk-favicon.png`
- `erpnext/public/css/cashbuk-auth.css`
- `erpnext/public/css/cashbuk-splash.css`
- `erpnext/public/js/cashbuk_version.js` (cache-busting via `?v=`; bump the version when branding assets change)

Never overwrite these with upstream `erpnext-logo.svg` or similar.

## 3. Auth and login UI

- `erpnext/templates/includes/login/cashbuk_auth.html`
- `erpnext/www/login.html` and `erpnext/www/login.py` (body class `hb-auth-page` is set in `login.py`; keep it so `cashbuk-auth.css` applies)
- `erpnext/www/complete_signup.html` and `complete_signup.py`
- `erpnext/www/switch-account.html` and `switch_account.py`
- `erpnext/www/update-password.html` and `update_password.py`
- `erpnext/templates/includes/footer/footer_powered.html`

Upstream ERPNext changes to these files are real and often needed (security and structural fixes). Port them, then re-apply the CashBuk layout, CSS classes, body class and copy.

## 4. Desk shell and setup wizard

- `erpnext/desktop_icon/erpnext.json` and `erpnext_settings.json` (CashBuk labels and icons)
- `erpnext/public/js/setup_wizard.js` (contains the wizard branding text)
- `erpnext/setup/setup_wizard/*` (wizard stages; `setup_wizard_stages = "erpnext.setup.setup_wizard.setup_wizard.get_setup_stages"`)
- `erpnext/startup/boot.py` (`boot_session`, `extend_bootinfo`)

The setup wizard has CashBuk defaults (see the recent `fix(setup): simplify CashBuk defaults wizard step` commit). Keep those defaults when upstream changes wizard stages.

## 5. HealthManager integration (preserve contract)

- `erpnext/cashbuk_setup.py`
  - `after_install`, `after_migrate`, `after_setup_wizard`, `on_company_update`
  - `ensure_shared_setup`, `ensure_company_setup_for_all_companies`, `ensure_facility_erp_setup`
  - `ensure_integration_id_fields`, `ensure_integration_id_uniqueness_indexes`, `validate_integration_id_uniqueness`
  - `ensure_bill_type_fields`, `derive_bill_type`, `backfill_bill_types`
  - `ensure_company_integration_fields`
  - `ensure_integration_user`, `integration_user_email`, `get_integration_credentials` (whitelisted)
  - shared service Items, revenue item groups, Modes of Payment, Cash Patient and Refund Vendor per facility
- `erpnext/healthbuk_erp_api.py` (whitelisted):
  - `get_logged_in_identity`, `get_lookups`, `find_document`, `lookup_customer`, `lookup_supplier`, `lookup_mode_of_payment` (`GET` or `POST`)
  - `create_branch`, `create_cost_center`, `create_item`, `upsert_item`, `upsert_cost_center`, `create_sales_invoice`, `create_purchase_invoice`, `create_payment_entry`, `create_document`, `apply_bill_edit`, `apply_bill_reversal` (`POST` only)
- `erpnext/tests/test_cashbuk_erp_setup.py`
- `erpnext/patches/v17_0/backfill_cashbuk_bill_type.py` (registered in `patches.txt`)

Contract rules:

- Preserve method names, argument names and response payload keys. HealthManager calls them directly.
- Every create is idempotent by `integration_id`. Do not remove the lookup before insert.
- `_find_by_integration_id` must add a `company` filter only when the target doctype has a `company` field. `Branch` and `Item` are not company-filtered the same way as company-scoped vouchers; do not reintroduce a hardcoded `company` lookup for global doctypes.
- Service Items are tagged `healthbuk-service:<slug>`. An unrelated product Item with the same code must never be converted or unrestricted.
- `healthbuk_bill_type` is a hardcoded `Select` custom field on `Sales Invoice` and `Purchase Invoice` (`General Bill`, `Medication Bill`, `Lab Bill`, `Radiology Bill`, `Deposit`, `Debt Recovery`, `Refund`, `Mixed`). It is derived server-side from synced service items; HealthManager does not need to send a separate bill type field.
- Bill type is returned in document summaries/find results and copied into edit/reversal adjustment invoices.
- The integration user is created by `ensure_integration_user()` on the `cashbuk.com` domain with the configured default roles (including `System Manager` in current code) and a `Company` User Permission. Do not add `Administrator`.
- `get_integration_credentials` returns the keys only to `Administrator` or `System Manager`.
- Company integration fields live on the dedicated `Integration` tab (`cb_integration_tab`, `integration_user`, `integration_email`, `integration_public_key`, `integration_secret_key`) and are synced in place by `ensure_company_integration_fields()`.
- The encrypted `integration_secret_key` on Company is stored on purpose so the keys can be shown again. Do not "fix" this into a consumed-secret pattern in a sync. Do not reintroduce a Company form reload when viewing the secret.

## 6. Deployment (CashBuk naming)

- `deployment/` (Docker Compose, WSL, Postgres-first, bind-mount model):
  - `cashbuk-compose.sh`, `cashbuk-refresh.sh` (`--fast`), `cashbuk-migrate.sh`, `cashbuk-build.sh`, `cashbuk-backup.sh`
  - `cashbuk-*.ps1` wrappers, `_compose.ps1`, `setup.ps1`, `setup.sh`, `deploy.sh`
  - `compose.local.yml`, `compose.postgres.yml`, `.env.example`
- `deployment/native/` (bare-metal Ubuntu + Postgres + nginx + supervisor bench):
  - `deploy.sh`, `setup.sh`, `backup.sh`, `refresh.sh`, `provision.sh`
  - `new-site.sh` (creates a site on the shared bench, builds assets, regenerates nginx, issues/reuses SSL, restarts services)
  - `MULTITENANT-PRODUCTION.md` (one bench, multiple sites over Frappe DNS multitenancy, one Postgres DB per site; site name = hostname)
- `scripts/refresh-cashbuk-docker.sh`
- Keep the `cashbuk-` prefix, the `frontend` site name in the local stack, the Postgres override wiring, the native multi-site deployment path and the bind mount of this repo at `apps/erpnext`.
- Do not take upstream deployment scripts wholesale. Take upstream fixes, then keep CashBuk names and env.

## 7. Generated and locked (never hand-merge)

- `erpnext/public/dist/*`: rebuild with `bench build --app erpnext`.
- `islands/yarn.lock`: keep upstream's version only when dependencies intentionally changed. Restore incidental build churn with `git checkout -- islands/yarn.lock`.

## 8. Translations and history

- `erpnext/translations/*.csv`: merge upstream keys. Keep CashBuk labels and the CashBuk product name.
- `erpnext/patches.txt`: append only. Never reorder applied entries. Never edit an applied patch file; add a new `erpnext/patches/v<N>_<M>/<name>.py` and register it at the end of `patches.txt`.

## 9. Do not revive (HealthBuk tenancy line)

These exist on the old `main` branch and must not appear on `main-app` unless explicitly requested:

- `erpnext/healthbuk_tenancy.py`
- `erpnext/healthbuk_modules.py`
- `erpnext/healthbuk_doctype_registry.py`
- `erpnext/healthbuk_install.py`
- `erpnext/healthbuk_integration.py`
- `erpnext/setup/doctype/facility_module/`
- hooks that register tenancy (`permission_query_conditions["*"]` → tenancy, `before_request` → tenancy, `on_session_creation` → tenancy, and so on)
- Facility roles enforced by request guards, menu gating or per-facility Custom DocPerm overrides

CashBuk is one site per facility. Each facility has its own site, so ERPNext's standard permissions apply. Native production hosts multiple facilities as separate sites on one bench using Frappe's DNS multitenancy (separate site folders and Postgres DBs); that is deployment-level isolation, not the removed app-level HealthBuk tenancy. Do not add the old HealthBuk tenancy code back into a sync.

The script checks for these files on both refs.

<!-- cashbuk-sync-refresh:start -->
## Auto-tracked CashBuk paths

Detected against the upstream merge-base by the `cashbuk-upstream-sync-refresh` skill.
Keep these listed when new CashBuk files or heavy customizations land.

| Path | Change | Fork diff | Review |
| --- | --- | --- | --- |
| `.github/workflows/deploy-aws.yml` | A | +85/-0 | PROTECTED, fork-only |
| `.github/workflows/deploy-docker.yml` | A | +85/-0 | PROTECTED, fork-only |
| `.gitignore` | M | +4/-0 | PROTECTED |
| `deployment/INSTALLATION-LINUX.md` | A | +272/-0 | PROTECTED, STOP-AND-ASK, fork-only |
| `deployment/INSTALLATION-WINDOWS.md` | A | +224/-0 | PROTECTED, STOP-AND-ASK, fork-only |
| `deployment/README.md` | A | +127/-0 | PROTECTED, STOP-AND-ASK, fork-only |
| `deployment/cashbuk-autostart.ps1` | A | +76/-0 | PROTECTED, STOP-AND-ASK, fork-only |
| `deployment/cashbuk-backup.ps1` | A | +14/-0 | PROTECTED, STOP-AND-ASK, fork-only |
| `deployment/cashbuk-build.ps1` | A | +10/-0 | PROTECTED, STOP-AND-ASK, fork-only |
| `deployment/cashbuk-down.ps1` | A | +6/-0 | PROTECTED, STOP-AND-ASK, fork-only |
| `deployment/cashbuk-migrate.ps1` | A | +7/-0 | PROTECTED, STOP-AND-ASK, fork-only |
| `deployment/cashbuk-refresh.ps1` | A | +18/-0 | PROTECTED, STOP-AND-ASK, fork-only |
| `deployment/cashbuk-restart.ps1` | A | +8/-0 | PROTECTED, STOP-AND-ASK, fork-only |
| `deployment/cashbuk-set-url.ps1` | A | +105/-0 | PROTECTED, STOP-AND-ASK, fork-only |
| `deployment/cashbuk-status.ps1` | A | +4/-0 | PROTECTED, STOP-AND-ASK, fork-only |
| `deployment/cashbuk-up.ps1` | A | +18/-0 | PROTECTED, STOP-AND-ASK, fork-only |
| `deployment/cashbuk-wsl-start.ps1` | A | +5/-0 | PROTECTED, STOP-AND-ASK, fork-only |
| `deployment/docker-production/README.md` | A | +165/-0 | PROTECTED, STOP-AND-ASK, fork-only |
| `deployment/docker-production/compose.prod.yml` | A | +28/-0 | PROTECTED, STOP-AND-ASK, fork-only |
| `deployment/native/README.md` | A | +200/-0 | PROTECTED, STOP-AND-ASK, fork-only |
| `skills/cashbuk-upstream-sync-refresh/SKILL.md` | A | +114/-0 | PROTECTED, fork-only |
| `skills/cashbuk-upstream-sync-refresh/scripts/refresh_sync_skill.py` | A | +553/-0 | PROTECTED, fork-only |
| `skills/cashbuk-upstream-sync/SKILL.md` | A | +138/-0 | PROTECTED, fork-only |
| `skills/cashbuk-upstream-sync/references/conflict-playbook.md` | A | +114/-0 | PROTECTED, fork-only |
| `skills/cashbuk-upstream-sync/references/verification.md` | A | +153/-0 | PROTECTED, fork-only |
<!-- cashbuk-sync-refresh:end -->
