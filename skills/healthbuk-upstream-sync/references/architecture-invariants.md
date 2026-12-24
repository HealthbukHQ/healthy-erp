# HealthBuk architecture invariants

These are the non-negotiable behaviors and code locations that upstream integration must preserve.

## 1. HealthBuk-owned modules and files

Do not drop or blindly replace:
- `erpnext/healthbuk.py` — deployment mode helpers (`cloud` / `self_hosted`) and single-facility validation
- `erpnext/healthbuk_tenancy.py` — tenant isolation, company/user policy, request guards, boot/menu filter
- `erpnext/healthbuk_modules.py` — selectable modules, module support map, facility module validation
- `erpnext/healthbuk_doctype_registry.py` — classification of all installed non-child DocTypes
- `erpnext/healthbuk_install.py` — roles, custom permission matrix, optional template fields, boot cache clearing
- `erpnext/setup/doctype/facility_module/` — child table for Facility `enabled_modules`
- `erpnext/patches/v17_0/setup_healthbuk_tenancy.py`
- `erpnext/patches/v17_0/align_healthbuk_facility_setup.py`
- `erpnext/tests/test_healthbuk_tenancy.py`
- `erpnext/tests/test_healthbuk_deployment.py`

If upstream adds a new upstream module or file in the same area, integrate it rather than replacing HealthBuk files.

## 2. Rebranding

Preserve:
- product title/UI naming: **HealthBuk ERP**
- violet HealthBuk logo asset (`erpnext/public/images/healthbuk-logo.png`)
- HealthBuk splash/loading behavior and asset cache busting (`erpnext/public/js/healthbuk_version.js`, `healthbuk-splash.css`)
- visible `Company` → `Facility` naming where already customized
- English/other translation entries in `erpnext/translations/en.csv` (merge upstream keys; keep our labels)
- upstream copyright/licence notices; never remove legal headers
- setup wizard persona slide removal and HealthBuk cloud prefill/lock

Search new upstream visible UI text for leftover ERPNext branding or unintended Company wording, but do not rewrite API names or internal identifiers.

## 3. Deployment modes

Preserve:
- site config `healthbuk_deployment_mode` and env `HEALTHBUK_DEPLOYMENT_MODE`
- `cloud`: shared platform, many facilities allowed, cloud setup forces/prefills `HealthBuk` (`abbr HB`)
- `self_hosted`: exactly one facility, second facility blocked server-side and in UI
- HealthBuk platform facility `is_platform_facility = 1`
- platform facility remains in DB for accounting/defaults but is hidden from non-platform users

## 4. Tenant isolation

Every operational record belongs to a Facility (`Company`) through:
- direct `company` field
- defined `LINK_RULES` path
- `Company Restriction` for restricted masters
- reference/contact/owner rules
- template optional `company`

Preserve:
- non-platform user membership from `User Permission` with `allow = Company`
- **fail closed** when user has no facility membership
- platform facility excluded from `get_allowed_companies`
- no facility of a record may change after creation
- links validated against same allowed facility set
- `get_permission_query_conditions` and document `has_permission`
- REST/API `before_request` guards: `QUERY` and `GET` are reads; `POST`/`PUT`/`PATCH`/`DELETE` are writes
- request guards for `/api/resource`, `/api/document`, `/api/doctype`, `/api/method`, client methods, uploads, reports, bulk routes
- only field pairs that actually exist on a DocType are used in reference query SQL (e.g. ToDo uses `reference_type`/`reference_name`)
- shared/platform internal writes with `ignore_permissions` are allowed only where needed for framework logging (`Activity Log`, `View Log`, etc.); external API writes remain denied
- `All Departments` root is shared for existing Department parent links

Do not trust upstream code that uses raw `frappe.get_all`/`frappe.db.get_value` for facility-owned data without checking tenancy/permission implications; follow existing scoped patterns.

## 5. Roles and permissions

Roles:
- `HealthBuk Superadmin` — platform-wide; also granted System Manager in cloud; full DocPerm matrix across installed DocTypes
- `Facility Admin` — facility-scoped admin; no System Manager/Administrator; manages own users and business setup
- `Facility User` — base facility role with functional roles; no Setup/Users/System workspaces by default

Preserve:
- `FACILITY_ROLE_CEILING`, `FORBIDDEN_FACILITY_ROLES`
- cloud restriction: hospital/facility users must never receive `Administrator` or `System Manager`
- facility admin creating a user only for own facility; new user gets `User Permission Company = own facility`
- facility admin cannot edit another facility's users or platform admins
- `HealthBuk Superadmin` and self-hosted `System Manager` platform behavior
- `healthbuk_install._desired_custom_permissions()` matrix and stale permission cleanup
- setup wizard cloud promotion to `HealthBuk Superadmin` + `System Manager`
- Company creation can assign a facility admin with roles, company permission, default company, and optional password; password is consumed and not retained on Company
- `scoped facility admins` cannot change platform flag, company name/abbr, group/parent, module list, or admin assignment fields

## 6. Restricted masters

`Item`, `Customer`, `Supplier`, and `Price List` use `Company Restriction`:
- `restrict_to_companies = 1` + `allowed_companies` restricts access
- `restrict_to_companies = 0` is an unrestricted/shared platform master, read-only for facilities
- facility-created masters are restricted to their facility by default
- shared/platform masters are managed by superadmin only
- `Price List` must remain in `RESTRICTABLE_MASTER_DOCTYPES` and in hooks/Quick Entry/link rules

## 7. Facility modules

Selectable modules:
`Accounts`, `Assets`, `Buying`, `CRM`, `Integrations`, `Maintenance`, `Manufacturing`, `Projects`, `Quality Management`, `Selling`, `Stock`, `Subcontracting`, `Support`, `Telephony`.

Preserve:
- `Accounts` default for new facilities; removable by superadmin
- module changes restricted to HealthBuk Superadmin (cloud) or self-hosted System Manager
- disabled module blocks lists/forms/search/create/submit/reports/linking/API for that module
- supporting masters stay accessible through `SUPPORT_DOCTYPES_BY_MODULE` when another enabled module needs them
- `Integrations` is treated as platform setup for facility menu visibility unless explicitly redesigned
- `Facility Module` child table and Company `enabled_modules`

## 8. Setup and menu architecture

Preserve the ownership policy:

### Facility Admin facility-owned setup
- `Company`
- `User`
- `User Permission`
- `Branch`
- `Department`
- `Designation`
- `Holiday List`
- `Authorization Rule`
- `Email Digest`
- `Transaction Deletion Record`
- `Call Log` only when `Telephony` enabled

### Optional-company templates (facility admin can manage own)
- `Letter Head`
- `Print Format`
- `Print Heading`
- `Email Template`

These use a `company` custom field created by `healthbuk_install.ensure_optional_template_fields()`. Blank/platform-facility records are shared read-only defaults; facility-owned records are editable only by that facility.

### Platform-only / Superadmin only
At minimum:
- System workspace and system logs/jobs/settings
- `Activity Log`, `Access Log`, `API Request Log`, `Error Log`, `View Log`, `Patch Log`, `Scheduled Job *`, `Background Task`, `RQ Job`, `RQ Worker`, `Console Log`, `Data Import`, `Bulk Transaction Log *`, `Rename Tool`, `System Health Report`
- Role permission setup pages (`permission-manager`, `print-format-builder`, etc.)
- platform integrations/telephony/email account configuration
- non-selectable global shells: System, Automation, Build, Data, Email, Flow, Geo, Studio, Website, Workflow, Integrations configuration, Printing configuration

### Shared read-only references
Global references like Role, UOM, Country, Currency, Tax Category, Item Group, Customer Group, Supplier Group, Territory, Payment Terms, Mode of Payment, etc. remain readable for form dropdowns/link selection but are hidden from facility management menus.

### Menu/boot filtering must preserve
- Setup/Users/Printing shells for Facility Admin only, with explicit item allowlists:
  - `FACILITY_ADMIN_SIDEBAR_ALLOW`
  - `FACILITY_ADMIN_ALLOWED_SHELLS`
- Facility User sees no Setup/Users/System shell and lands in enabled business modules
- non-selectable shells default hidden for facility roles
- shared/platform setup items hidden from all facility module menus
- workspace pages/cards/charts filtered to enabled modules / platform restrictions
- `allowed_reports`, `page_info`, `dashboards`, `module_app`, `entity_module`, `dock`, `app_data` filtered consistently
- `PLATFORM_ONLY_PAGES` hides platform pages
- `bootinfo` cache is invalidated after setup/code deploy (`frappe.cache.delete_key("bootinfo")`)

## 9. Organization ownership and naming

- `Branch`, `Designation`, `Holiday List` are facility-owned direct DocTypes with required `company`
- naming includes company abbreviation (`Name - ABBR`) where applicable
- creation by Facility Admin auto-defaults/stamps own facility
- company cannot be changed after creation
- `Department` tree root `All Departments` is shared for parent links
- seeded facility designations are copied from platform facility via `copy_platform_designations` / `seed_facility_designations`
- `copy_platform_designations` uses bulk insert for performance; new facilities receive copies during Company insert

## 10. Hooks invariants (`erpnext/hooks.py`)

Preserve these hooks and merge upstream additions without replacing our list entries:
- `permission_query_conditions["*"]`: list combining inherited company restriction + `erpnext.healthbuk_tenancy.get_permission_query_conditions`
- `has_permission["*"]`: list combining inherited + `erpnext.healthbuk_tenancy.has_permission`
- `Item`, `Customer`, `Supplier`, `Price List`: company restriction hooks
- `before_request`: `erpnext.healthbuk_tenancy.before_request`
- `on_session_creation`: list including portal + tenancy
- `setup_wizard_complete`: `erpnext.healthbuk_tenancy.after_setup_wizard` (get_hooks normalizes to list)
- `after_migrate`: list including territory restriction + `erpnext.healthbuk_install.after_migrate`
- `extend_bootinfo`: list including existing ERPNext hooks + tenancy extend_bootinfo
- `doc_events["*"]["validate"]`: tenancy policy first, then upstream hooks
- `doc_events["Company"]["on_update"]`: clear caches, seed designations, assign facility admin
- `doc_events["User"]`: employee role validation, after_insert user policy, on_update hooks + user cache clear
- `Item/Customer/Supplier/Price List` validate allowed companies
- `after_install` calls `ensure_healthbuk_setup`
- `boot_session`, `before_request`, `app_include_js/css`, `app_home`, logo/app branding

Do not let upstream replace these with plain strings or drop custom entries.

## 11. Company / Facility invariants

Preserve on `Company`:
- `is_platform_facility` flag
- `enabled_modules` Facility Module table
- `facility_admin_name`, `facility_admin_email`, `facility_admin_password` (custom fields in `company.json`)
- `validate_single_facility` and `validate_facility_modules`
- protected fields for non-platform edits
- `company.js` read-only module/admin fields when `frappe.boot.healthbuk_can_manage_modules === false`
- `company.js` facility form scripts syntax must remain valid (`node --check`)
- cloud setup wizard forcing HealthBuk/HB; platform flag set during cloud install
- Company `on_update` clears bootinfo cache, seeds designations, assigns admin

## 12. Install script and migrations invariants

`healthbuk_install.py` must keep:
- `ensure_roles()`
- `cleanup_orphan_permissions()` for discarded `Facility`/`HealthBuk *` DocTypes
- `_desired_custom_permissions()` including facility-owned, optional templates, shared read-only, superadmin all; excluding platform-only from facility roles
- `ensure_custom_permissions()` batch upsert and stale platform-only cleanup
- `ensure_optional_template_fields()` custom fields on Letter Head/Print Format/Print Heading/Email Template
- `ensure_company_modules()` with `healthbuk_skip_module_auth`
- `ensure_superadmin()` cloud normalization
- `after_migrate()` calls same sync path and clears `bootinfo`
- patch `align_healthbuk_facility_setup` drops legacy unique indexes, backfills company ownership, copies designations

Never edit applied patches; add new migration patches for new changes.

## 13. Bootinfo cache and restart behavior

After Python hook/boot/server changes:
- `bench --site <site> clear-cache`
- delete `bootinfo` cache key: `frappe.cache.delete_key("bootinfo")`
- restart backend, queue-short, queue-long, scheduler containers/services
- after JS/CSS changes run `bench build --app erpnext`
- restore incidental `islands/yarn.lock` changes from build unless dependencies intentionally changed

## 14. SQL / database compatibility

- Prefer Frappe Query Builder for new code.
- MariaDB is the reference behavior; keep PostgreSQL compatibility in mind (see `.github/helper/postgres_compat.py`).
- Our raw tenancy SQL uses Frappe's existing backtick/ifnull translation on PostgreSQL; avoid MySQL-only functions/patterns.
- Reference query conditions must only use columns present on the target DocType (see ToDo bug fix).
- New migrations should be idempotent where practical and should not damage existing HealthBuk/Arena data.
