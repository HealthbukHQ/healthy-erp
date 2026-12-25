# Copyright (c) 2026, Frappe Technologies Pvt. Ltd. and contributors
# For license information, please see license.txt

"""Backfill HealthBuk roles, permissions, platform facility modules and cleanup."""

import frappe

from erpnext.healthbuk import is_cloud
from erpnext.healthbuk_doctype_registry import (
	FACILITY_ADMIN_SETUP_DOCTYPES,
	FACILITY_BUSINESS_DOCTYPES,
	FACILITY_OWNED_SETUP_DOCTYPES,
	FACILITY_OPTIONAL_DOCTYPES,
	PLATFORM_ONLY_DOCTYPES,
	SHARED_PLATFORM_DOCTYPES,
	USER_OWNED_SHARED_DOCTYPES,
)
from erpnext.healthbuk_modules import (
	DEFAULT_FACILITY_MODULES,
	clear_module_cache,
)

SUPERADMIN_ROLE = "HealthBuk Superadmin"
FACILITY_ADMIN_ROLE = "Facility Admin"
FACILITY_USER_ROLE = "Facility User"

ORPHAN_DOCTYPES = (
	"Facility",
	"Facility Branch",
	"Facility Settings",
	"HealthBuk Audit Entry",
	"HealthBuk Alert",
)

PERMISSION_FLAG_KEYS = (
	"read",
	"write",
	"create",
	"delete",
	"submit",
	"cancel",
	"amend",
	"report",
	"export",
	"import",
	"share",
	"print",
	"email",
	"select",
)

FACILITY_ADMIN_FULL_FLAGS = {
	"read": 1,
	"write": 1,
	"create": 1,
	"delete": 1,
	"submit": 1,
	"cancel": 1,
	"amend": 1,
	"report": 1,
	"export": 1,
	"import": 1,
	"share": 1,
	"print": 1,
	"email": 1,
	"select": 1,
}

FACILITY_READ_FLAGS = {
	"read": 1,
	"report": 1,
	"print": 1,
	"email": 1,
	"select": 1,
}

FACILITY_USER_REFERENCE_FLAGS = {
	"read": 1,
	"write": 1,
	"create": 1,
	"delete": 1,
	"report": 1,
	"print": 1,
	"email": 1,
	"share": 1,
	"select": 1,
}

FACILITY_USER_BASE_DOCTYPES = {
	"Company",
	"Fiscal Year",
	"Currency",
	"Country",
	"Role",
	"Module Def",
	"UOM",
	"Item",
	"Customer",
	"Supplier",
	"Price List",
	"Warehouse",
	"Cost Center",
	"Account",
}


def ensure_roles():
	for role in (SUPERADMIN_ROLE, FACILITY_ADMIN_ROLE, FACILITY_USER_ROLE):
		if frappe.db.exists("Role", role):
			continue
		frappe.get_doc(
			{
				"doctype": "Role",
				"role_name": role,
				"desk_access": 1,
				"is_custom": 1,
			}
		).insert(ignore_permissions=True)


def cleanup_orphan_permissions():
	# Remove rows left by the discarded separate-app attempt.
	for doctype in ORPHAN_DOCTYPES:
		if frappe.db.exists("DocType", doctype):
			continue
		frappe.db.delete(
			"Custom DocPerm",
			{"parent": doctype},
		)
		frappe.db.delete(
			"DocPerm",
			{"parent": doctype},
		)
	# Drop custom permission rows for roles that are not part of the platform.
	for role in ("HealthBuk Admin", "Facility Owner"):
		if not frappe.db.exists("Role", role):
			cleanup_role = role
			frappe.db.delete("Custom DocPerm", {"role": cleanup_role})
			frappe.db.delete("Has Role", {"role": cleanup_role})


def _desired_custom_permissions() -> dict[tuple[str, str], dict]:
	desired: dict[tuple[str, str], dict] = {}

	# Business DocTypes (direct, restricted, contact, link, reference) use
	# standard ERPNext permissions through the user's module roles.  Only
	# non-business ownership/configuration rows stay in Custom DocPerm.
	for doctype in sorted(FACILITY_ADMIN_SETUP_DOCTYPES):
		desired[(doctype, FACILITY_ADMIN_ROLE)] = FACILITY_ADMIN_FULL_FLAGS
	for doctype in sorted(FACILITY_OWNED_SETUP_DOCTYPES):
		desired[(doctype, FACILITY_USER_ROLE)] = FACILITY_READ_FLAGS

	for doctype in sorted(FACILITY_USER_BASE_DOCTYPES):
		# Business DocTypes in this list are covered by standard ERPNext roles.
		if doctype in FACILITY_BUSINESS_DOCTYPES:
			continue
		desired.setdefault((doctype, FACILITY_ADMIN_ROLE), FACILITY_READ_FLAGS)

	# Company: facility admins may edit their facility but not create/delete it.
	desired[("Company", FACILITY_ADMIN_ROLE)] = {
		"read": 1,
		"write": 1,
		"report": 1,
		"print": 1,
		"email": 1,
		"share": 1,
		"select": 1,
	}
	desired[("Company", FACILITY_USER_ROLE)] = FACILITY_READ_FLAGS
	desired[("User", FACILITY_ADMIN_ROLE)] = {
		"read": 1,
		"write": 1,
		"create": 1,
		"report": 1,
		"print": 1,
		"email": 1,
		"select": 1,
	}
	desired[("User Permission", FACILITY_ADMIN_ROLE)] = {
		"read": 1,
		"write": 1,
		"create": 1,
		"delete": 1,
		"report": 1,
		"print": 1,
		"select": 1,
	}
	desired[("User Permission", FACILITY_USER_ROLE)] = FACILITY_READ_FLAGS

	# Optional-company templates: facilities can manage their own copies;
	# platform defaults (blank company) remain read-only through tenancy checks.
	for doctype in sorted(FACILITY_OPTIONAL_DOCTYPES):
		desired[(doctype, FACILITY_ADMIN_ROLE)] = FACILITY_ADMIN_FULL_FLAGS
		desired[(doctype, FACILITY_USER_ROLE)] = FACILITY_READ_FLAGS

	# Shared platform setup stays read-only for facility roles, except
	# platform-only system/log tools which are superadmin-only.
	for doctype in sorted(SHARED_PLATFORM_DOCTYPES):
		if doctype in PLATFORM_ONLY_DOCTYPES:
			continue
		desired[(doctype, FACILITY_ADMIN_ROLE)] = FACILITY_READ_FLAGS
		if doctype in FACILITY_USER_BASE_DOCTYPES:
			desired[(doctype, FACILITY_USER_ROLE)] = FACILITY_READ_FLAGS

	# Per-user shared preferences: facility roles can manage their own record;
	# tenancy hooks enforce that only the owning user can read/write it.
	for doctype in sorted(USER_OWNED_SHARED_DOCTYPES):
		desired[(doctype, FACILITY_ADMIN_ROLE)] = FACILITY_ADMIN_FULL_FLAGS
		desired[(doctype, FACILITY_USER_ROLE)] = FACILITY_USER_REFERENCE_FLAGS

	# The platform superadmin keeps full access to non-business DocTypes.
	# Business DocTypes keep standard DocPerm and platform-admin bypass in
	# erpnext.healthbuk_tenancy.has_permission/get_permission_query_conditions.
	for doctype in frappe.get_all(
		"DocType", filters={"istable": 0}, pluck="name", ignore_permissions=True
	):
		if doctype in FACILITY_BUSINESS_DOCTYPES:
			continue
		desired[(doctype, SUPERADMIN_ROLE)] = FACILITY_ADMIN_FULL_FLAGS
	return desired


def remove_business_custom_permissions():
	"""Delete Custom DocPerm rows so ERPNext standard DocPerm applies again."""
	if not FACILITY_BUSINESS_DOCTYPES:
		return
	parents = sorted(FACILITY_BUSINESS_DOCTYPES)
	frappe.db.delete("Custom DocPerm", {"parent": ("in", parents)})


def ensure_custom_permissions():
	from frappe.permissions import setup_custom_perms

	desired = _desired_custom_permissions()
	# Business DocTypes must use standard ERPNext permissions.
	remove_business_custom_permissions()
	# Remove stale facility-role custom permissions for platform-only system tools.
	if PLATFORM_ONLY_DOCTYPES:
		frappe.db.delete(
			"Custom DocPerm",
			{
				"parent": ("in", sorted(PLATFORM_ONLY_DOCTYPES)),
				"role": ("in", [FACILITY_ADMIN_ROLE, FACILITY_USER_ROLE]),
			},
		)
	existing_parents = set(
		frappe.get_all(
			"Custom DocPerm",
			pluck="parent",
			distinct=True,
			limit_page_length=0,
			ignore_permissions=True,
		)
	)
	customizable = set()
	for doctype in sorted({doctype for doctype, _role in desired}):
		if not frappe.db.exists("DocType", doctype):
			continue
		meta = frappe.get_meta(doctype)
		if meta.istable:
			continue
		customizable.add(doctype)
		if doctype not in existing_parents:
			setup_custom_perms(doctype)
			existing_parents.add(doctype)

	rows = frappe.get_all(
		"Custom DocPerm",
		filters={
			"role": ("in", [FACILITY_ADMIN_ROLE, FACILITY_USER_ROLE, SUPERADMIN_ROLE]),
			"if_owner": 0,
		},
		fields=["name", "parent", "role", "permlevel", *PERMISSION_FLAG_KEYS],
		limit_page_length=0,
		ignore_permissions=True,
	)
	existing = {}
	for row in rows:
		existing.setdefault((row.parent, row.role, row.permlevel or 0), row)

	entries = {(doctype, role, 0): flags for (doctype, role), flags in desired.items()}
	# Roles is a permlevel 1 table on User; Facility Admin needs write access there
	# to assign the functional roles allowed by validate_user_policy.
	entries[("User", FACILITY_ADMIN_ROLE, 1)] = {"read": 1, "write": 1}

	for (doctype, role, permlevel), flags in entries.items():
		if doctype not in customizable:
			continue
		values = {key: 0 for key in PERMISSION_FLAG_KEYS}
		values.update(flags)
		row = existing.get((doctype, role, permlevel))
		if row:
			changed = {
				key: value
				for key, value in values.items()
				if (row.get(key) or 0) != (value or 0)
			}
			if changed:
				frappe.db.set_value("Custom DocPerm", row.name, changed)
			continue
		doc = frappe.get_doc(
			{
				"doctype": "Custom DocPerm",
				"parent": doctype,
				"parenttype": "DocType",
				"parentfield": "permissions",
				"role": role,
				"permlevel": permlevel,
				"if_owner": 0,
				**values,
			}
		)
		doc.insert(ignore_permissions=True)


def ensure_company_modules():
	clear_module_cache()
	previous_module_skip = getattr(frappe.flags, "healthbuk_skip_module_auth", False)
	frappe.flags.healthbuk_skip_module_auth = True
	try:
		for company in frappe.get_all("Company", pluck="name", ignore_permissions=True):
			if frappe.db.exists(
				"Facility Module",
				{"parent": company, "parenttype": "Company", "parentfield": "enabled_modules"},
			):
				continue
			doc = frappe.get_doc("Company", company)
			for module in DEFAULT_FACILITY_MODULES:
				doc.append("enabled_modules", {"module_name": module})
			doc.flags.ignore_permissions = True
			doc.save(ignore_permissions=True)
	finally:
		frappe.flags.healthbuk_skip_module_auth = previous_module_skip
	clear_module_cache()


def ensure_superadmin():
	if not is_cloud():
		return
	# Every user carrying the superadmin role must also be a System Manager.
	for user in frappe.get_all(
		"Has Role",
		filters={"role": SUPERADMIN_ROLE, "parenttype": "User"},
		pluck="parent",
		ignore_permissions=True,
	):
		if user in ("Administrator", "Guest"):
			continue
		if frappe.db.exists("Has Role", {"parent": user, "role": "System Manager"}):
			continue
		add_role(user, "System Manager")

	non_admin_superadmins = [
		user
		for user in frappe.get_all(
			"Has Role",
			filters={"role": SUPERADMIN_ROLE, "parenttype": "User"},
			pluck="parent",
			ignore_permissions=True,
		)
		if user not in ("Administrator", "Guest")
	]
	if non_admin_superadmins:
		return

	# Promoted first cloud administrator otherwise.
	candidates = frappe.get_all(
		"User",
		filters={"enabled": 1, "name": ("not in", ["Administrator", "Guest"])},
		fields=["name"],
		order_by="creation asc",
		limit_page_length=0,
		ignore_permissions=True,
	)
	for candidate in candidates:
		roles = set(frappe.get_roles(candidate.name))
		if "System Manager" in roles:
			add_role(candidate.name, SUPERADMIN_ROLE)
			add_role(candidate.name, "System Manager")
			break


def add_role(user: str, role: str):
	if not frappe.db.exists("Role", role):
		return
	if frappe.db.exists("Has Role", {"parent": user, "role": role}):
		return
	doc = frappe.get_doc("User", user)
	doc.append("roles", {"role": role})
	doc.flags.ignore_permissions = True
	doc.flags.ignore_validate = True
	doc.save(ignore_permissions=True)



OPTIONAL_TEMPLATE_COMPANY_FIELDS = {
	"Letter Head": "letter_head_name",
	"Print Format": "doc_type",
	"Print Heading": "print_heading",
	"Email Template": "subject",
}


def ensure_optional_template_fields():
	from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

	fields = {}
	for doctype, insert_after in OPTIONAL_TEMPLATE_COMPANY_FIELDS.items():
		if not frappe.db.exists("DocType", doctype):
			continue
		if frappe.get_meta(doctype).get_field("company"):
			continue
		fields[doctype] = [
			{
				"fieldname": "company",
				"fieldtype": "Link",
				"label": "Company",
				"options": "Company",
				"insert_after": insert_after,
				"in_standard_filter": 1,
			}
		]
	if fields:
		create_custom_fields(fields, ignore_validate=True)


FACILITY_SETUP_COMPANY_FIELDS = {
	"Fiscal Year": "year",
	"Finance Book": "finance_book_name",
	"Mode of Payment": "mode_of_payment",
	"Payment Terms Template": "template_name",
	"Cheque Print Template": "bank_name",
}


def ensure_facility_owned_setup_fields():
	"""Give facility-owned Setup DocTypes a company link like optional templates."""
	from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

	fields = {}
	for doctype, insert_after in FACILITY_SETUP_COMPANY_FIELDS.items():
		if not frappe.db.exists("DocType", doctype):
			continue
		if frappe.get_meta(doctype).get_field("company"):
			continue
		fields[doctype] = [
			{
				"fieldname": "company",
				"fieldtype": "Link",
				"label": "Company",
				"options": "Company",
				"insert_after": insert_after,
				"in_standard_filter": 1,
			}
		]
	if fields:
		create_custom_fields(fields, ignore_validate=True)


def ensure_healthbuk_setup():
	ensure_roles()
	cleanup_orphan_permissions()
	ensure_optional_template_fields()
	ensure_facility_owned_setup_fields()
	ensure_company_modules()
	ensure_custom_permissions()
	ensure_superadmin()
	ensure_platform_admin_roles()
	clear_module_cache()
	try:
		frappe.cache.delete_key("bootinfo")
	except Exception:
		pass
	frappe.clear_cache()


def ensure_platform_admin_roles():
	from erpnext.healthbuk_tenancy import sync_user_facility_module_roles

	users = set()
	for role in (SUPERADMIN_ROLE, "System Manager"):
		users.update(
			frappe.get_all(
				"Has Role",
				filters={"role": role, "parenttype": "User"},
				pluck="parent",
				ignore_permissions=True,
			)
		)
	for user in users:
		sync_user_facility_module_roles(user)


def after_migrate():
	ensure_roles()
	cleanup_orphan_permissions()
	ensure_optional_template_fields()
	ensure_facility_owned_setup_fields()
	ensure_company_modules()
	ensure_custom_permissions()
	ensure_superadmin()
	ensure_platform_admin_roles()
	clear_module_cache()
	try:
		frappe.cache.delete_key("bootinfo")
	except Exception:
		pass
	frappe.clear_cache()
