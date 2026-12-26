# HealthBuk architecture invariants

These are the non-negotiable behaviors and code locations that upstream integration must preserve.

## 1. HealthBuk-owned modules and files

Do not drop or blindly replace:
- `erpnext/healthbuk.py` — deployment mode helpers (`cloud` / `self_hosted`) and single-facility validation
- `erpnext/healthbuk_tenancy.py` — tenant isolation, company/user policy, request guards, boot/menu filter
- `erpnext/healthbuk_modules.py` — selectable modules, module support map, facility module validation
- `erpnext/healthbuk_doctype_registry.py` — classification of all installed non-child DocTypes
- `erpnext/healthbuk_install.py` — roles, custom permission matrix, optional template fields, boot cache clearing
- `erpnext/healthbuk_integration.py` — facility integration account/API keys
- `erpnext/healthbuk_erp_setup.py` — HealthManager sync fields, shared revenue items/item groups, product defaults, Modes of Payment and per-facility Cash Patient / Refund Vendor
- `erpnext/healthbuk_erp_api.py` — whitelisted HealthManager sync endpoints (idempotent create/submit and lookups)
- `erpnext/setup/doctype/facility_module/` — child table for Facility `enabled_modules`
- `erpnext/patches/v17_0/setup_healthbuk_tenancy.py`
- `erpnext/patches/v17_0/align_healthbuk_facility_setup.py`
- `erpnext/patches/v17_0/setup_healthbuk_erp_integration.py`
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
- `HealthBuk Superadmin` — platform-wide; also granted System Manager in cloud; full access via tenancy platform-admin bypass/hooks for business DocTypes and Custom DocPerm matrix for non-business DocTypes; platform admins also receive the standard business roles so role-based list queries work without Custom DocPerm overrides
- `Facility Admin` — facility-scoped admin; no System Manager/Administrator; manages own users and business setup
- `Facility User` — base facility role with functional roles; no Setup/Users/System workspaces by default

Preserve:
- `FACILITY_ROLE_CEILING`, `FORBIDDEN_FACILITY_ROLES`
- cloud restriction: hospital/facility users must never receive `Administrator` or `System Manager`
- facility admin creating a user only for own facility; new user gets `User Permission Company = own facility`
- facility admin cannot edit another facility's users or platform admins
- `HealthBuk Superadmin` and self-hosted `System Manager` platform behavior
- `healthbuk_install._desired_custom_permissions()` only emits Custom DocPerm rows for non-business ownership/setup records; business DocTypes use ERPNext standard DocPerm through the user's module roles (`MODULE_STANDARD_ROLES`, synced for enabled modules within `FACILITY_ROLE_CEILING`). The one-time `remove_facility_business_custom_permissions` patch removes old business overrides; `ensure_custom_permissions()` does not wipe manual business permission edits on later migrates.
- setup wizard cloud promotion to `HealthBuk Superadmin` + `System Manager`
- Company creation can assign a facility admin with roles, company permission, default company, and optional password; password is consumed and not retained on Company
- `scoped facility admins` cannot change platform flag, company name/abbr, group/parent, module list, or admin assignment fields
- the facility integration account is a system-created `Facility User` (plus standard module user roles within `FACILITY_ROLE_CEILING`) with a `Company` User Permission for its facility; it must never receive `Facility Admin`, `System Manager`, `Administrator`, or `HealthBuk Superadmin`, and only the superadmin can enable/disable it, change its email, or rotate its API keys

## 6. Restricted masters

`Item`, `Customer`, `Supplier`, and `Price List` use `Company Restriction`:
- `restrict_to_companies = 1` + `allowed_companies` restricts access
- `restrict_to_companies = 0` is an unrestricted/shared platform master, read-only for facilities
- facility-created masters are restricted to their facility by default
- shared/platform masters are managed by superadmin only
- `Price List` must remain in `RESTRICTABLE_MASTER_DOCTYPES` and in hooks/Quick Entry/link rules

## 7. Facility modules

Selectable modules (the 8 module picker options):
`Accounts`, `Buying`, `Selling`, `Stock`, `Manufacturing`, `Projects`, `Assets`, `Quality Management`.

The former selectable modules (`CRM`, `Integrations`, `Maintenance`, `Subcontracting`, `Support`, `Telephony`, plus `EDI`) were removed from the picker and from `SELECTABLE_MODULES` in the `fix/healthbuk-module-access` change. They remain in `NON_SELECTABLE_BUSINESS_MODULES` and their business DocTypes are blocked for every facility (URL, list, form, report and API), except shared masters that another module needs through `SUPPORT_DOCTYPES_BY_MODULE` (for example `Item`/`Supplier` used by Subcontracting). Do not bring them back into the picker or remove this block unless explicitly decided.

Preserve:
- `Accounts` default for new facilities; removable by superadmin
- module changes restricted to HealthBuk Superadmin (cloud) or self-hosted System Manager
- D1 module rule in `healthbuk_modules.facility_supports_doctype` / `facility_supports_item`:
  - disabled enabled-selectable module blocks lists/forms/search/create/submit/reports/linking/API for module-owned items
  - an item owned by more than one selectable module (verified `SHARED_ITEM_MODULES` map: pages such as Selling + Accounts `point-of-sale`, plus 39 cross-module reports checked against installed workspace/sidebar links) is allowed when any owning module is enabled
  - shared masters in `SUPPORT_DOCTYPES_BY_MODULE` (Customer, Supplier, Item, Price List, Warehouse, taxes, payment terms, ...) stay open even when their owning module is off, including when no module is enabled
  - `NON_SELECTABLE_BUSINESS_MODULES` (CRM, Support, Maintenance, Subcontracting, Telephony, EDI, Integrations) are blocked even though they have no picker option; shared support-list masters stay readable
  - base-module pages/reports (owned only by Core/System/Users/Build/Custom/Regional etc.) have no selectable owner and are blocked for facilities unless explicitly allow-listed: only Desk shell pages `dashboard-view`, `desktop`, `notifications`, `profile`, `search` and the `Home` workspace are allowed; `PLATFORM_ONLY_PAGES` (including `permission-manager`) stay blocked by URL/API; base-module reports are blocked by URL/API
  - module rule only adds a block; roles and facility scope still apply
- ownership lookups are request-cached (`get_owning_modules` + one batched module map per page/report/workspace type) so a full menu does not issue one lookup per item
- `Facility Module` child table and Company `enabled_modules`; picker limited to the 8 modules in `company.js` and `facility_module.json`

## 8. Setup and menu architecture

Preserve the ownership policy:

### Facility Admin facility-owned setup
- `Company` (includes the read-only `HealthBuk Integration` section for Facility Admin; only the superadmin can change integration settings or keys, and Facility User cannot see the section)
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

### D5 Setup split (the only explicit gate)

Platform-only Setup (superadmin only; read-only for facilities, hidden from facility menus):
- `Currency`, `Currency Exchange`, `Currency Exchange Settings`, `Accounts Settings`, `Accounting Dimension`, `Account Category`, `Financial Report Template`, `Subscription Settings`, `Tax Category`, `Tax Withholding Group`

Facility-owned Setup (each facility manages its own; Facility Admin writes, Facility User reads):
- `Finance Book`, `Payment Terms Template`, `Cheque Print Template`, `Cost Center`, `Dunning Type`, `Journal Entry Template`, `Lower Deduction Certificate`, `Fiscal Year`, `Mode of Payment`
- `Finance Book`, `Payment Terms Template`, `Cheque Print Template` have no company link, so they get one through `healthbuk_install.ensure_facility_owned_setup_fields()` (idempotent custom field, same pattern as optional template fields) and are scoped per facility.
- `Fiscal Year` and `Mode of Payment` do not get a `company` field; they are scoped through their existing per-company child tables (`companies` / `Fiscal Year Company` and `accounts` / `Mode of Payment Account`) in query conditions, document checks, validation and link/reference SQL. Records with no child company rows are platform-wide defaults: readable by facilities, read-only for them, editable only by superadmin. New facility Fiscal Year records default to the facility's company row; new Mode of Payment records need a company account row for the facility.

### Platform-only / Superadmin only
At minimum:
- System workspace and system logs/jobs/settings
- `Activity Log`, `Access Log`, `API Request Log`, `Error Log`, `View Log`, `Patch Log`, `Scheduled Job *`, `Background Task`, `RQ Job`, `RQ Worker`, `Console Log`, `Data Import`, `Bulk Transaction Log *`, `Rename Tool`, `System Health Report`
- Role permission setup pages (`permission-manager`, `print-format-builder`, etc.)
- platform integrations/telephony/email account configuration
- non-selectable global shells: System, Automation, Build, Data, Email, Flow, Geo, Studio, Website, Workflow, Integrations configuration, Printing configuration

### Shared read-only references
Global references like Role, UOM, Country, Currency, Item Group, Customer Group, Supplier Group, Territory, Payment Terms, etc. remain readable for form dropdowns/link selection. Platform-only Setup items above are hidden from facility menus; other shared setup links in a business workspace follow ERPNext workspace visibility and the user's role.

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
- `doc_events["Company"]["on_update"]`: clear caches, seed designations, assign facility admin, sync module roles, sync integration account, create facility ERP sync masters (`Cash Patient`, `HealthBuk Refund Vendor`, Mode of Payment Account rows)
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
- `integration_enabled`, `integration_email`, `integration_user`, `integration_public_key`, `integration_secret_key` (custom fields in `company.json`), managed by `erpnext/healthbuk_integration.py`; there is no integration password. Only the superadmin can change integration fields. The encrypted `integration_secret_key` copy is the intentional exception to the consumed-password rule: it is kept so the facility admin can copy the connection details to HealthBuk apps, and the plaintext is fetched only through the whitelisted `get_integration_credentials` method. Turning integration off disables the user, clears its API keys, and clears the stored public/secret copies without deleting the user.
- `company.js` read-only module/admin/integration fields when `frappe.boot.healthbuk_can_manage_modules === false`; facility admin sees integration details read-only with copy actions, while superadmin gets the Yes/No radio (shown as radio buttons), email override and Rotate Keys action
- `company.js` facility form scripts syntax must remain valid (`node --check`)
- cloud setup wizard forcing HealthBuk/HB; platform flag set during cloud install
- Company `on_update` clears bootinfo cache, seeds designations, assigns admin, syncs module roles, and syncs the integration account

## 12. Install script and migrations invariants

`healthbuk_install.py` must keep:
- `ensure_roles()`
- `cleanup_orphan_permissions()` for discarded `Facility`/`HealthBuk *` DocTypes
- `_desired_custom_permissions()` emits rows only for non-business records: Company/User/User Permission, facility-admin/setup records (D5 facility-owned + organization setup), optional templates, shared read-only setup, user-owned shared preferences, and superadmin for non-business DocTypes. Business DocTypes (`FACILITY_BUSINESS_DOCTYPES`: direct/restricted/contact/link/reference minus facility-admin setup) get no Custom DocPerm rows and use standard ERPNext DocPerm through module roles.
- `ensure_custom_permissions()` batch upsert and stale platform-only cleanup only; it must not remove business DocPerm rows on migrate, so manual edits survive
- `ensure_facility_owned_setup_fields()` custom `company` field on Finance Book, Payment Terms Template, Cheque Print Template only
- `remove_facility_business_custom_permissions` is a self-contained one-time patch (frozen Business DocType list, inline field creation, no live helper imports) that removes old business Custom DocPerm overrides and adds the three setup company fields idempotently; role sync runs from `after_migrate`, not the patch
- module role sync (`MODULE_STANDARD_ROLES` + `sync_*_facility_module_roles`) grants standard ERPNext roles for enabled modules to Facility Admin/User within `FACILITY_ROLE_CEILING`; platform admins receive the role ceiling's standard business roles for list/query permission checks
- `ensure_optional_template_fields()` custom fields on Letter Head/Print Format/Print Heading/Email Template
- `ensure_company_modules()` with `healthbuk_skip_module_auth`
- `ensure_superadmin()` cloud normalization
- `after_migrate()` calls same sync path and clears `bootinfo`
- patch `align_healthbuk_facility_setup` drops legacy unique indexes, backfills company ownership, copies designations
- `healthbuk_erp_setup.ensure_erp_integration_setup()` (called by install/after_migrate and patch `setup_healthbuk_erp_integration`) adds `integration_id` custom fields on Sales Invoice/Payment Entry/Purchase Invoice/Item/Cost Center, seeds shared revenue Item Groups/service Items (`General Bill`, `Medication Bill`, `Lab Bill`, `Radiology Bill`, `Deposit`, `Debt Recovery`) plus the purchase-only `Refund` item, product Items Group/UOM defaults (`Products`, `Nos`), shared Modes of Payment (`Cash`, `Bank`, `Mobile Money`, `Cheque`), per-company Mode of Payment Account rows and per-facility restricted `Cash Patient` Customer / `HealthBuk Refund Vendor` Supplier. System service Items are tagged with an `integration_id` (`healthbuk-service:<slug>`) so an unrelated product Item with the same code is never converted or unrestricted.
- `healthbuk_erp_api` endpoints (`create_*`, `find_document`, `lookup_*`, `get_lookups`) create/submit supported documents idempotently by `integration_id`, use the facility's group Cost Center as the default Cost Center parent, fill Payment Entry accounts from company defaults and Mode of Payment rows, and expose payment/invoice account defaults plus service/refund items. Lookup endpoints only create missing facility setup for the integration user or platform superadmin; other facility users get read-only lookups.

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
