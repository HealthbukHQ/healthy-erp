# Classification playbook for upstream additions

Use this decision tree for every new upstream DocType, field, menu item, report, page, dashboard, card, or API route. When uncertain, stop and ask; do not default new items to visible/shared.

## New DocType — check order

1. **Child table** (`istable = 1`): inherits parent classification; do not add to registry sets.
2. **Platform-only/system/log/tool?**
   Examples: system logs, background jobs, data import/export tooling, rename tools, integration credentials/configuration, system health, permission-management pages, global system settings, single global settings.
   → add to `PLATFORM_ONLY_DOCTYPES` if read/write must be denied; hide from menus. If a platform settings DocType is needed read-only by facility forms, keep it shared read-only and only hide it from menus.
3. **Facility direct owned?**
   Has a `company` Link to Company and is business/operational data belonging to one facility.
   → add to `FACILITY_DIRECT_DOCTYPES`; ensure `company` stamping/query/link validation; decide whether Facility Admin can manage it. Business DocTypes get no Custom DocPerm rows (standard ERPNext DocPerm + module roles); only facility-owned/admin Setup records go in `FACILITY_ADMIN_SETUP_DOCTYPES` / `_desired_custom_permissions`. If the DocType already has a per-company child table instead of a single `company` link (like `Fiscal Year` and `Mode of Payment`), scope it through `FACILITY_CHILD_SCOPED_SETUP_DOCTYPES` and the child-table checks rather than adding a redundant field.
   Special exceptions: per prior decisions `Authorization Rule`, `Email Digest`, `Transaction Deletion Record`, Organization setup (`Branch`, `Department`, `Designation`, `Holiday List`) are facility-admin managed; platform/system exceptions go to step 2.
4. **Restricted master?**
   Shared master pattern like Item/Customer/Supplier/Price List with Company Restriction.
   → add to `FACILITY_RESTRICTED_DOCTYPES`, ensure `Company Restriction` fields/hooks/link rules.
5. **Optional-company template?**
   Print/email template that facilities may customize while keeping platform defaults.
   → add to `FACILITY_OPTIONAL_DOCTYPES`, add custom `company` field through `ensure_optional_template_fields()`, update template tenancy checks/query/menu allowlists/permissions.
6. **Contact/Address?**
   → `FACILITY_CONTACT_DOCTYPES`.
7. **System/user admin?**
   Company/User/User Permission style.
   → `FACILITY_SYSTEM_DOCTYPES` and add explicit policy in tenancy.
8. **Link-owned operational DocType (no own company)?**
   Ownership derives from a parent/field link (e.g. Item Price, Batch, Workstation, Call Log).
   → add to `FACILITY_LINK_DOCTYPES`, add `LINK_RULES`, update query/link validation and tests.
9. **Reference/companion DocType?**
   Comments, files, versions, communications, notifications, workflow actions,ToDos, etc.
   → `FACILITY_REFERENCE_DOCTYPES`, update reference field pairs if new field names.
10. **Shared read-only reference/setup?**
    Global references/settings not owned by a facility (Role, UOM, Country, Currency, Tax Category, Item Group, Customer Group, Supplier Group, Territory, Payment Terms, etc.).
    → `SHARED_PLATFORM_DOCTYPES`; read-only for facilities. Platform-only Setup items go in `PLATFORM_ONLY_SETUP_DOCTYPES` (hidden from facility menus); facility-owned Setup items go in `FACILITY_OWNED_SETUP_DOCTYPES` + `FACILITY_DIRECT_DOCTYPES` and either get a `company` field via `ensure_facility_owned_setup_fields()` or use `FACILITY_CHILD_SCOPED_SETUP_DOCTYPES` when they already have per-company child rows.
11. **Anything else**:
    fail closed. Do not leave unclassified; `test_every_installed_doctype_is_classified` must pass.

## New fields on existing DocTypes

- New `company` field on a standard DocType: decide ownership mode; avoid duplicate custom field if upstream adds field previously created via custom field helper.
- New company-scoped operational field: update registry/link rules/menu if needed.
- New setup setting on global Single DocTypes: keep Superadmin-only; if facility-specific behavior is needed, add explicit facility field/child table/doctype rather than exposing a global Single.

## New menu / sidebar / workspace / report / page / dashboard / card

Default for facility roles: **hidden until explicitly approved**.

- Add facility-admin setup item only if it belongs to facility-owned management → update `FACILITY_ADMIN_SIDEBAR_ALLOW` and permissions/tests.
- Add business module item → ensure module is one of the 8 in `SELECTABLE_MODULES` (and in `MODULE_STANDARD_ROLES`) / `SUPPORT_DOCTYPES_BY_MODULE` if needed; generic D1 filters handle read permission, the verified shared ownership map (`SHARED_ITEM_MODULES`, covering cross-module pages and reports) and enabled modules. Enabled selectable modules get full ERPNext behavior; legacy non-selectable business modules are explicitly blocked through `NON_SELECTABLE_BUSINESS_MODULES`, with support-list masters staying readable. Do not reintroduce business Custom DocPerm overrides.
- Add platform/system/global setup item → hide from facility roles; if platform-only, add to `PLATFORM_ONLY_DOCTYPES`/`PLATFORM_ONLY_PAGES`.
- New Workspace page:
  - selectable business module: gated by enabled modules
  - non-selectable platform workspace: hidden for facility roles except explicitly allowlisted `Home`
  - filter workspace content blocks (number cards/charts/shortcuts/quick lists/onboarding) so platform/global data does not leak.
- New Report:
  - selectable module enabled → visible if ref DocType allowed
  - base-module report (Core/System/Users/Build/Custom/etc., no selectable owner) → hidden/blocked by URL/API unless explicitly added to `BASE_MODULE_ALLOWED_REPORTS`
  - non-selectable legacy business module report (CRM/Support/Subcontracting/etc.) → blocked by URL/API
  - add to tests if risk of platform data exposure.
- New Page link/route: add to `PLATFORM_ONLY_PAGES` if platform configuration/editor/wizard/backup style.
- New Number Card/Chart: verify module is facility-enabled and query respects tenancy; otherwise filter out for facility roles.
- New Dashboard: non-selectable module dashboards hidden; report/dashboard data must respect tenancy.

## New API routes / client methods

Update `before_request`, `_guard_client_method`, `_guard_doctype_request`, `CLIENT_METHODS`, and form target extraction when relevant.

Rules:
- `GET` and `QUERY` → read permission
- `POST` on collection → create
- `PUT`/`PATCH`/`DELETE` on document → write/delete
- `/api/v2/document/<DocType>?QUERY` list requests are reads (regression fix `399cffd`)
- method routes with form `doctype`/`name`/`doc`/`docs` must be guarded
- uploads/attachments guard attached document write/read
- report run/export guard report module and ref DocType
- platform-only DocTypes remain denied

## Permissions matrix updates

In `healthbuk_install._desired_custom_permissions`:
- business direct/restricted/contact/link/reference DocTypes → no Custom DocPerm rows; standard ERPNext DocPerm + module roles (`MODULE_STANDARD_ROLES`)
- facility-admin/facility-owned setup (organization setup + D5 facility-owned) → Facility Admin full; facility-owned also Facility User read
- optional templates → Facility Admin full; Facility User read
- shared platform setup → Facility Admin read (except platform-only); Facility User read only for base DocTypes
- platform-only → no Facility Admin/User custom rows; cleanup stale rows
- superadmin → full flags only for non-business installed non-child DocTypes (platform admin still bypasses via tenancy hooks)
- User role table permlevel 1 row for Facility Admin remains required for staff role assignment
- the self-contained one-time patch `remove_facility_business_custom_permissions` deletes old business overrides; `ensure_custom_permissions()` must not wipe them on every migrate

## Tests to add or update

- classification invariant + registry disjointness
- facility vs superadmin query/list/get denial for new platform-only DocTypes
- facility scoping/auto-stamp/immutability for new direct/link/restricted DocTypes
- menu/boot visibility for superadmin vs Facility Admin vs Facility User
- report/page/workspace filtering if menu/shell changed
- API/list QUERY read path if request guards changed
- optional template read/write shared-vs-own behavior
