# Conflict playbook

Resolve conflicts by meaning, never by `-X ours`, `-X theirs` or "accept incoming". For each conflicted file:

1. Read the upstream change and its reason (`git log -1 -p <source> -- <file>`).
2. Read the CashBuk change on the target (`git log -p <merge-base>..<target> -- <file>`).
3. Write the merged result so both intents survive.
4. Re-check the CashBuk markers in `scripts/upstream_delta.py` (the `MARKERS` list) against the result.

Stage each resolved file with `git add <file>` only after it passes the checks in `verification.md`.

## Stop and ask first

Do not resolve these silently. Show the user the conflict and the upstream intent, then wait:

- `erpnext/hooks.py` conflict that touches a CashBuk value, or removes a hook
- `erpnext/www/login*`, `complete_signup*`, `switch*`, `update*` when upstream rewrote the auth flow (not just a bug fix)
- `erpnext/setup/setup_wizard/*` or `public/js/setup_wizard.js` when upstream changed stages or the first screens
- `erpnext/setup/doctype/company/*` when upstream changed the Company schema, form layout, or its validation
- `erpnext/startup/boot.py` when upstream changed session boot data
- `erpnext/setup/install.py` (branding and setup functions)
- `erpnext/cashbuk_setup.py` or `erpnext/healthbuk_erp_api.py` when upstream touched the same function
- anything under `deployment/`
- a migration that changes existing facility data, or a new DocType or field that needs a CashBuk decision
- a change that affects HealthManager bill type derivation or the `healthbuk_bill_type` field
- a major Frappe or Python dependency jump

## `erpnext/hooks.py`

Merge both sides and keep every CashBuk value listed in `protected-files.md` section 1.

- If upstream adds a hook, append it to the existing list. Do not collapse a list to a string.
- If upstream changes a plain-string hook that CashBuk also uses, convert it to a list that contains both entries.
- Keep `app_title`, `app_logo_url`, `app_include_js`, `app_include_css`, `website_context`, `setup_wizard_complete` and the `after_migrate` list exactly as CashBuk defines them.
- Keep the `Company` `on_update` list with `erpnext.cashbuk_setup.on_company_update`.

## Auth and login pages (`www/login*`, `complete_signup*`, `switch*`, `update*`, `templates/includes/login/*`)

- Take upstream's fix for the logic (validation, security, redirects).
- Re-apply CashBuk's layout, CSS class names, the `hb-auth-page` body class (in `login.py`), the copy and the `cashbuk-auth.css` include.
- If the upstream template renames a block that CashBuk overrides, update CashBuk's override to the new block name and test both login and the reset flow.
- Route names stay `/login`, `/update-password`, `/complete-signup`, `/switch-account`.

## Setup wizard (`setup/setup_wizard/*`, `public/js/setup_wizard.js`)

- Keep CashBuk wording ("Let's set up CashBuk for your facility.") and the CashBuk defaults step.
- Accept upstream functional fixes. If upstream adds a stage, keep it and the CashBuk stage data.
- Keep `setup_wizard_complete = erpnext.cashbuk_setup.after_setup_wizard`. Its work (shared setup and facility ERP setup) must still run.
- Do not reintroduce a cloud tenancy or multi-facility flow.

## Company (`setup/doctype/company/*`)

- Merge upstream fields and validations. Keep CashBuk's Company integration custom fields: `cb_integration_tab`, `integration_user`, `integration_email`, `integration_public_key`, `integration_secret_key`.
- Keep the Company integration actions in `company.js` (copy/view/regenerate). Do not reintroduce a form reload when viewing the secret.
- Keep `ensure_company_integration_fields()` syncing fields in place and `doc_events["Company"]["on_update"]` wired to `erpnext.cashbuk_setup.on_company_update`.
- If upstream reorders the form layout, keep the CashBuk integration fields on the dedicated Integration tab.
- Keep `company.json` valid JSON. Run `python -m json.tool`.

## `setup/install.py`

- Keep `apply_cashbuk_branding()` and its hook wiring.
- Merge upstream install steps around it. Keep the block that imports and calls `erpnext.cashbuk_setup.after_install` inside `after_install`.

## `startup/boot.py`

- Merge upstream boot data. Keep the existing `extend_bootinfo` hook list and any CashBuk boot fields.

## HealthManager integration (`cashbuk_setup.py`, `healthbuk_erp_api.py`)

- Merge upstream changes that touch shared helpers (company defaults, party lookup, Mode of Payment, document submit) into the CashBuk functions. Do not change the contract.
- Preserve the method names and payloads listed in `protected-files.md` section 5.
- Keep every create idempotent by `integration_id`.
- Keep `_find_by_integration_id` metadata-aware: add `company` only for doctypes that have a `company` field. Do not break Branch or other global doctypes.
- Keep `healthbuk_bill_type` as a hardcoded `Select` on `Sales Invoice` and `Purchase Invoice`, derived server-side from synced service items. Keep `ensure_bill_type_fields()`, `derive_bill_type()`, `backfill_bill_types()`, and the `v17_0.backfill_cashbuk_bill_type` patch registered.
- Keep `bill_type` in document summaries/find responses and in edit/reversal adjustment invoices.
- Keep the `integration_id` uniqueness indexes and validator wired in `hooks.py`.
- If upstream changes a submit or validation path that these functions call, re-run `test_cashbuk_erp_setup` before you accept the result.

## `erpnext/patches.txt` and `erpnext/patches/*`

- Append new upstream entries at the end in upstream order, keeping CashBuk's own entries in their current order.
- Never reorder or edit an applied patch. If upstream changed an applied patch, leave the old file alone and add a new patch that fixes existing data.
- New CashBuk data fixes go in a new `erpnext/patches/v<N>_<M>/<name>.py`, registered at the end of `patches.txt`.
- Avoid destructive migrations. Make them idempotent and check that a fresh install and an existing site both pass.

## Translations (`erpnext/translations/*.csv`)

- Merge new upstream keys. Keep CashBuk labels and product wording when the key exists in both.
- Do not alter legal headers or copyright notices.

## Built assets (`erpnext/public/dist/*`) and lockfiles

- Never hand-merge generated bundles. Take either side, then run `bench build --app erpnext`.
- `islands/yarn.lock`: take upstream's version only when dependencies changed on purpose. Otherwise `git checkout -- islands/yarn.lock`.

## Deployment (`deployment/*`, `scripts/refresh-cashbuk-docker.sh`)

- Keep CashBuk names: `cashbuk-*` scripts, `frontend` local site, the Postgres override (`compose.postgres.yml`) and the bind mount of the repo at `apps/erpnext`.
- Keep the native bare-metal production path in `deployment/native/` intact: `new-site.sh` creates a site, build, nginx config and SSL; `MULTITENANT-PRODUCTION.md` documents one bench with one Postgres DB per site (DNS multitenancy, site name = hostname). This is Frappe site isolation, not the removed HealthBuk app-level tenancy.
- Take upstream fixes to generic logic. Reapply CashBuk env names and paths.
- Stop and ask if upstream changed compose services, volumes, native provisioning scripts, nginx/supervisor config or DB wiring in a conflicting way.

## Python and JS from upstream (not CashBuk-owned)

- Accept upstream for pure ERPNext modules. Still scan new visible strings for leftover "ERPNext" branding where CashBuk shows the text.
- If an upstream change touches a raw SQL query, check both MariaDB and PostgreSQL (see `verification.md`).
- For JS conflicts, resolve the source and validate with `node --check`.

## Never do

- Re-add HealthBuk tenancy, module gating, tenant registry or per-facility Custom DocPerm overrides to make a test pass.
- Push to the target branch directly.
- Force-push the sync branch.
- Squash or rebase the upstream merge commit (the fork uses `--no-ff` so later `merge-base` calculations stay meaningful).
