# Conflict playbook

Resolve conflicts by ownership and architecture meaning, never wholesale `ours`/`theirs`.

## HealthBuk-owned files

Examples:
- `erpnext/healthbuk_tenancy.py`
- `erpnext/healthbuk_modules.py`
- `erpnext/healthbuk_install.py`
- `erpnext/healthbuk_doctype_registry.py`
- `erpnext/healthbuk.py`
- HealthBuk patches/tests/facility module

If upstream touches the same concept:
1. Understand the upstream fix.
2. Port it into the HealthBuk structure.
3. Preserve existing signature/behavior expected by tests.
4. Add a test for the combined behavior.

If upstream adds a file with same path (rare), keep both changes intentionally; do not delete HealthBuk logic.

## `erpnext/hooks.py`

This is a common conflict file. Merge both sides and preserve:
- wildcard `permission_query_conditions["*"]` list (inherited + tenancy)
- wildcard `has_permission["*"]` list (inherited + tenancy)
- explicit Item/Customer/Supplier/Price List company restriction hooks
- `before_request`
- `on_session_creation` list
- `setup_wizard_complete`
- `after_migrate` list
- `extend_bootinfo` list
- `doc_events["*"]["validate"]` tenancy hook first
- Company on_update list (cache clear, seed designations, assign facility admin)
- User validate/after_insert/on_update entries
- `after_install`, branding/app hooks, JS/CSS includes

If upstream added a new hook entry, add it alongside ours. Do not collapse lists into single strings.

## `erpnext/setup/doctype/company/*`

Merge upstream fields/validations and keep HealthBuk fields/behavior:
- `is_platform_facility`
- `enabled_modules` / Facility Module
- `facility_admin_name`, `facility_admin_email`, `facility_admin_password`
- `validate_single_facility`, `validate_facility_modules`
- cloud HealthBuk prefill/lock, platform flag
- protected fields for non-platform edits
- facility admin creation/password consumption
- `company.js` onload read-only logic and valid syntax
- `company_list.js` self-hosted no-add behavior if still present

If upstream changes Company form layout, retain our fields in a sensible section/order.

## `erpnext/stock/doctype/price_list/price_list.json` and `company_restriction.py`

Keep:
- `restrict_to_companies`, `allowed_companies` fields
- Price List in `RESTRICTABLE_MASTER_DOCTYPES`
- explicit Price List permission/query hooks
- item price link rules referencing price_list
- Quick Entry/duplicate fields compatibility
- shared/unrestricted read-only rule for facilities

## Setup wizard / install

Preserve:
- cloud HealthBuk/HB forcing and lock
- self-hosted single-facility flow
- setup wizard complete hook promotion of cloud operator to `HealthBuk Superadmin` + `System Manager`
- after-install `ensure_healthbuk_setup()`
- install fixtures platform flag
- if upstream adds wizard stages/hooks, keep our stage data and after-complete hook

## `erpnext/startup/boot.py`

Merge upstream boot data additions; preserve:
- `bootinfo.healthbuk_deployment_mode`
- existing boot company filtering/fields
- tenancy `extend_bootinfo` hook remains registered
- clear bootinfo cache after deploy/setup

## Delete/lifecycle/reference quirks

Preserve:
- reference query conditions only use fields that exist on DocType meta (ToDo fix)
- `Department` root `All Departments` shared link compatibility
- platform-only internal logs (e.g. `Activity Log` via `ignore_permissions=True`) allowed while external API reads/writes denied
- `QUERY` treated as read in request guards
- D1 module rule (8 selectable modules; enabled selectable modules get full ERPNext behavior; shared items allowed when any selectable owner enabled; support-list masters stay open; `NON_SELECTABLE_BUSINESS_MODULES` are blocked for every facility) — preserve the explicit non-selectable block and do not restore broad blocking for selectable/enabled modules
- business DocTypes have no Custom DocPerm overrides; do not bring back facility Custom DocPerm rows for them

## Migrations / patches

- Never edit an applied patch file in `erpnext/patches.txt`.
- Keep upstream patches in upstream order; ensure our patches remain listed in valid execution order.
- If upstream renames/merges a doctype or changes defaults, add a new patch to fix existing DB data/permissions rather than rewriting old patches.
- For new upstream DocTypes/fields requiring classification/permission sync, update registry/install and run migrate/after-migrate.
- Avoid destructive data migrations; back up/rollback or use idempotent updates.
- Existing HealthBuk/Arena data must survive.

## Translations / branding

- Merge upstream `erpnext/translations/en.csv` additions with our keys.
- Preserve custom labels (Company→Facility where UI-facing, HealthBuk title/logo).
- Do not alter legal copyright/licence headers/comments.
- Check new upstream JS/Python/HTML visible strings for leftover ERPNext branding.
- Keep UI brand assets; do not overwrite `healthbuk-logo.png` with upstream logo.

## Frontend / lockfiles / builds

- Resolve source JS/JSON conflicts semantically; validate with `node --check`.
- Run `bench build --app erpnext` if JS/CSS changed.
- Prefer upstream lockfile changes when upstream intentionally updates dependencies.
- Do not commit incidental `islands/yarn.lock` mutation caused only by local asset build; restore if dependencies did not change.
- Do not manually merge generated/bundled assets.

## Upstream-only files

Accept upstream changes for pure upstream code/docs/tests. Still scan new visible labels and run targeted tests; if an upstream file imports HealthBuk concepts, treat it as shared architecture.

## When to stop

Stop and ask the user rather than resolving silently if:
- conflict involves security/tenancy/permission semantics not covered by tests
- new DocType/menu/report/page has unclear facility policy
- upstream changed database schema in a way requiring data backfill
- upstream removed a hook/field that HealthBuk depends on
- merge would affect deployment files or major dependency versions
- large conflicts appear in `Company`, `hooks.py`, `boot.py`, setup wizard, or migrations
