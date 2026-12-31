# Copyright (c) 2026, Frappe Technologies Pvt. Ltd. and contributors
# For license information, please see license.txt

"""CashBuk facility tenant isolation, roles and module enforcement.

A tenant is a Facility (``Company``).  Every operational record belongs to a
facility through its own ``company`` field, a link path, a
:class:`CompanyRestriction`, or the owner/reference handled here.

The rules are enforced on the server:

* non-platform users only see the facilities they have a ``Company`` User
  Permission for (fail closed when they have none);
* the CashBuk operator facility is hidden from every non-platform user;
* DocTypes missing from :mod:`erpnext.healthbuk_doctype_registry` are denied;
* a facility's enabled modules gate DocTypes and the module workspaces;
* shared platform setup records are read-only for facilities;
* a document's facility cannot be changed after creation, and linked records
  must belong to the same allowed facility set.
"""

from __future__ import annotations

import json
import re
from urllib.parse import unquote

import frappe
from frappe import _
from frappe.utils import cint

from erpnext.healthbuk_doctype_registry import (
	FACILITY_CHILD_SCOPED_SETUP_DOCTYPES,
	FACILITY_CONTACT_DOCTYPES,
	FACILITY_DIRECT_DOCTYPES,
	FACILITY_LINK_DOCTYPES,
	FACILITY_OPTIONAL_DOCTYPES,
	FACILITY_REFERENCE_DOCTYPES,
	FACILITY_RESTRICTED_DOCTYPES,
	FACILITY_SYSTEM_DOCTYPES,
	PLATFORM_ONLY_DOCTYPES,
	PLATFORM_ONLY_SETUP_DOCTYPES,
	SHARED_PLATFORM_DOCTYPES,
	USER_OWNED_SHARED_DOCTYPES,
)
from erpnext.healthbuk_modules import (
	DEFAULT_FACILITY_MODULES,
	NON_SELECTABLE_BUSINESS_MODULES,
	PLATFORM_ONLY_PAGES,
	SELECTABLE_MODULE_SET,
	SELECTABLE_MODULES,
	base_module_item_allowed,
	can_manage_facility_modules,
	clear_module_cache,
	facility_supports_doctype,
	facility_supports_doctype_for_modules,
	facility_supports_item,
	facility_supports_module,
	get_enabled_modules_for_companies,
	get_facility_modules,
	get_owning_modules,
	get_required_module_roles,
)

SUPERADMIN_ROLE = "HealthBuk Superadmin"
FACILITY_ADMIN_ROLE = "Facility Admin"
FACILITY_USER_ROLE = "Facility User"

FACILITY_ROLES = frozenset({FACILITY_ADMIN_ROLE, FACILITY_USER_ROLE})
PLATFORM_ADMIN_ROLES = frozenset({SUPERADMIN_ROLE, "System Manager"})
FORBIDDEN_FACILITY_ROLES = frozenset(
	{
		"Administrator",
		"System Manager",
		SUPERADMIN_ROLE,
		"HealthBuk Admin",
		"Workspace Manager",
		"System Manager",
		"Script Manager",
		"Website Manager",
	}
)
# Roles a Facility Admin may grant to its own staff.
FACILITY_ROLE_CEILING = frozenset(
	{
		FACILITY_ADMIN_ROLE,
		FACILITY_USER_ROLE,
		"Accounts User",
		"Accounts Manager",
		"Accounts Read Only",
		"Sales User",
		"Sales Manager",
		"Sales Master Manager",
		"Purchase User",
		"Purchase Manager",
		"Purchase Master Manager",
		"Stock User",
		"Stock Manager",
		"Item Manager",
		"Delivery User",
		"Delivery Manager",
		"Manufacturing User",
		"Manufacturing Manager",
		"Production Planner",
		"Projects User",
		"Projects Manager",
		"Assets User",
		"Assets Manager",
		"Support Team",
		"Support User",
		"CRM User",
		"CRM Manager",
		"Quality Manager",
		"Quality User",
		"Maintenance User",
		"Maintenance Manager",
		"HR User",
		"HR Manager",
		"Employee",
	}
)

READ_PTYPES = frozenset({"read", "select", "report", "print", "email", "export", "share"})
WRITE_PTYPES = frozenset({"write", "create", "delete", "submit", "cancel", "amend", "import"})

# Shared platform setup is read-only for facilities.  None of the shared
# reference/setup DocTypes are facility editable in this version.
FACILITY_MANAGEABLE_SHARED_DOCTYPES: frozenset[str] = frozenset()

# Link/companion DocTypes that inherit ownership from another document.
LINK_RULES = {
	"Activity Cost": (("employee", "Employee"),),
	"Appointment": (("party", "Customer"),),
	"Asset Activity": (("asset", "Asset"),),
	"Asset Maintenance Log": (("asset_maintenance", "Asset Maintenance"),),
	"Asset Shift Allocation": (("asset", "Asset"),),
	"Bank Guarantee": (
		("bank_account", "Bank Account"),
		("account", "Account"),
		("project", "Project"),
		("customer", "Customer"),
		("supplier", "Supplier"),
	),
	"Bank Statement Import Log": (("bank_account", "Bank Account"),),
	"Batch": (("item", "Item"),),
	"BOM Update Log": (("current_bom", "BOM"), ("new_bom", "BOM")),
	"Call Log": (("customer", "Customer"), ("call_received_by", "Employee")),
	"Cashier Closing": (("user", "User"),),
	"Contract": (("party_name", "Customer"),),
	"Coupon Code": (("customer", "Customer"), ("pricing_rule", "Pricing Rule")),
	"Delivery Schedule Item": (("sales_order", "Sales Order"),),
	"Downtime Entry": (("workstation", "Workstation"),),
	"Item Alternative": (("item_code", "Item"),),
	"Item Lead Time": (("item_code", "Item"),),
	"Item Manufacturer": (("item_code", "Item"),),
	"Item Price": (
		("item_code", "Item"),
		("customer", "Customer"),
		("supplier", "Supplier"),
		("price_list", "Price List"),
	),
	"Packing Slip": (("delivery_note", "Delivery Note"),),
	"Party Link": (("primary_party", "Customer"),),
	"Party Specific Item": (("party", "Customer"),),
	"Process Payment Reconciliation Log": (
		("process_pr", "Process Payment Reconciliation"),
	),
	"Process Period Closing Voucher": (("parent_pcv", "Period Closing Voucher"),),
	"Process Subscription": (("subscription", "Subscription"),),
	"Product Bundle": (("new_item_code", "Item"),),
	"Project Update": (("project", "Project"),),
	"Service Level Agreement": (("entity", "Customer"),),
	"Shipment": (("pickup_company", "Company"), ("delivery_company", "Company")),
	"Subcontracting BOM": (("finished_good", "Item"),),
	"Subscription Plan": (("cost_center", "Cost Center"), ("price_list", "Price List")),
	"Supplier Scorecard": (("supplier", "Supplier"),),
	"Workstation": (("warehouse", "Warehouse"),),
}

REFERENCE_FIELD_PAIRS = (
	("reference_doctype", "reference_name"),
	("reference_type", "reference_name"),
	("ref_doctype", "docname"),
	("ref_doctype", "ref_docname"),
	("reference_doctype", "reference_docname"),
	("source_doctype", "source_name"),
	("document_type", "document_name"),
	("attached_to_doctype", "attached_to_name"),
)

REFERENCE_TYPES_WITH_OWNER_FALLBACK = frozenset(
	{"Comment", "Communication", "File", "Document Follow", "Notification Log", "ToDo", "Version"}
)


# ---------------------------------------------------------------------------
# Identity, facilities and module helpers
# ---------------------------------------------------------------------------


def is_platform_admin(user: str | None = None) -> bool:
	if not user:
		user = frappe.session.user
	if not user or user == "Guest":
		return False
	if user == "Administrator":
		return True
	roles = set(frappe.get_roles(user))
	if SUPERADMIN_ROLE in roles or "System Manager" in roles:
		return True
	return False


def is_facility_admin(user: str | None = None) -> bool:
	if not user:
		user = frappe.session.user
	if not user or is_platform_admin(user):
		return False
	return FACILITY_ADMIN_ROLE in set(frappe.get_roles(user))


def _get_user_company_permissions(user: str) -> set[str]:
	rows = frappe.get_all(
		"User Permission",
		filters={"user": user, "allow": "Company"},
		fields=["for_value", "applicable_for"],
		ignore_permissions=True,
	)
	companies = set()
	for row in rows:
		if row.applicable_for and row.applicable_for not in ("Company", "User Permission"):
			continue
		if row.for_value:
			companies.add(row.for_value)
	return companies


def _platform_facilities() -> set[str]:
	try:
		return set(
			frappe.get_all(
				"Company",
				filters={"is_platform_facility": 1},
				pluck="name",
				ignore_permissions=True,
			)
		)
	except Exception:
		return set()


def get_allowed_companies(user: str | None = None) -> set[str] | None:
	"""Companies the user may access.

	Returns ``None`` for platform administrators (unrestricted).  For every
	other user it returns a set, possibly empty (fail closed).  The CashBuk
	operator facility is never returned for a non-platform user.
	"""
	if not user:
		user = frappe.session.user
	if not user or user == "Guest":
		return None
	if is_platform_admin(user):
		return None
	companies = _get_user_company_permissions(user)
	if not companies:
		return set()
	existing = set(
		frappe.get_all(
			"Company",
			filters={"name": ("in", sorted(companies))},
			pluck="name",
			ignore_permissions=True,
		)
	)
	return existing - _platform_facilities()


def get_default_company_for_user(user: str | None = None) -> str | None:
	allowed = get_allowed_companies(user)
	if allowed is None:
		return None
	if not allowed:
		return None
	if len(allowed) == 1:
		return next(iter(allowed))
	try:
		default = frappe.defaults.get_user_default("Company", user=user)
	except Exception:
		default = None
	if default in allowed:
		return default
	return sorted(allowed)[0]


def get_user_enabled_modules(user: str | None = None) -> set[str]:
	if is_platform_admin(user):
		return set(SELECTABLE_MODULES)
	allowed = get_allowed_companies(user) or set()
	modules: set[str] = set()
	for company in allowed:
		modules.update(get_facility_modules(company))
	return modules


def _module_item_allowed(
	item_type: str,
	name: str,
	enabled_modules: set[str],
	module_hint: str | None = None,
) -> bool:
	owners = get_owning_modules(item_type, name)
	if module_hint:
		owners.add(module_hint)
	if not owners:
		return True
	if any(owner in SELECTABLE_MODULE_SET for owner in owners):
		return bool(owners.intersection(enabled_modules))
	if any(owner in NON_SELECTABLE_BUSINESS_MODULES for owner in owners):
		return False
	if item_type in ("page", "report", "workspace"):
		return base_module_item_allowed(item_type, name)
	return True


def _report_allowed(
	name: str,
	enabled_modules: set[str],
	module_hint: str | None = None,
) -> bool:
	"""Menu/boot visibility for reports: selectable owner must be enabled."""
	owners = get_owning_modules("report", name)
	if module_hint:
		owners.add(module_hint)
	if any(owner in SELECTABLE_MODULE_SET for owner in owners):
		return bool(owners.intersection(enabled_modules))
	if any(owner in NON_SELECTABLE_BUSINESS_MODULES for owner in owners):
		return False
	if owners:
		return base_module_item_allowed("report", name)
	return True


def _supported_companies(doctype: str, companies: set[str]) -> set[str]:
	return {company for company in companies if facility_supports_doctype(doctype, company)}


def _child_scoped_setup_info(doctype: str | None):
	return FACILITY_CHILD_SCOPED_SETUP_DOCTYPES.get(doctype or "")


def _doc_child_companies(doc) -> set[str]:
	info = _child_scoped_setup_info(getattr(doc, "doctype", None))
	if not info:
		return set()
	fieldname, _child_doctype = info
	return {
		row.get("company")
		for row in (doc.get(fieldname) or [])
		if row.get("company")
	}


def _doc_has_child_rows(doc) -> bool:
	info = _child_scoped_setup_info(getattr(doc, "doctype", None))
	if not info:
		return False
	fieldname, _child_doctype = info
	return bool(doc.get(fieldname) or [])


def _child_scope_condition_sql(doctype: str, alias: str, companies: set[str]) -> str:
	fieldname, child_doctype = FACILITY_CHILD_SCOPED_SETUP_DOCTYPES[doctype]
	child_table = _table(child_doctype)
	dt_esc = frappe.db.escape(doctype)
	field_esc = frappe.db.escape(fieldname)
	values = _sql_in(companies)
	base = (
		f"`hb_sc`.`parent` = {alias}.`name` and "
		f"`hb_sc`.`parenttype` = {dt_esc} and `hb_sc`.`parentfield` = {field_esc}"
	)
	return (
		f"(not exists (select 1 from {child_table} `hb_sc` where {base}) "
		f"or exists (select 1 from {child_table} `hb_sc` where {base} "
		f"and `hb_sc`.`company` in ({values})))"
	)


def _user_can_manage_target_user(actor: str, target_user: str, allowed: set[str]) -> bool:
	if actor == target_user:
		return True
	if not target_user:
		return is_facility_admin(actor)
	if is_platform_admin(target_user):
		return False
	if not is_facility_admin(actor):
		return False
	target_companies = _get_user_company_permissions(target_user)
	if not target_companies:
		return False
	return target_companies.issubset(allowed) and bool(allowed)


def _can_access_restricted_master(doc, allowed: set[str]) -> bool:
	if doc.doctype not in FACILITY_RESTRICTED_DOCTYPES:
		return False
	companies = _supported_companies(doc.doctype, allowed)
	if not companies:
		return False
	if not doc.get("restrict_to_companies"):
		# Unrestricted masters are deliberately shared by a platform admin.
		return True
	doc_companies = {
		row.get("company")
		for row in (doc.get("allowed_companies") or [])
		if row.get("company")
	}
	return bool(companies.intersection(doc_companies))


def _can_write_restricted_master(doc, allowed: set[str]) -> bool:
	if doc.doctype not in FACILITY_RESTRICTED_DOCTYPES:
		return False
	companies = _supported_companies(doc.doctype, allowed)
	if not companies:
		return False
	if not doc.get("restrict_to_companies"):
		# Shared masters are managed by the platform superadmin only.
		return False
	doc_companies = {
		row.get("company")
		for row in (doc.get("allowed_companies") or [])
		if row.get("company")
	}
	# A master shared between facilities is also superadmin-managed.
	return bool(doc_companies) and doc_companies.issubset(companies)


def _get_reference_links(doc) -> list[tuple[str, str]]:
	links = []
	for dt_field, name_field in REFERENCE_FIELD_PAIRS:
		doctype = doc.get(dt_field)
		name = doc.get(name_field)
		if doctype and name:
			links.append((doctype, name))
	return links


def _get_doc_link_pairs(doc) -> list[tuple[str, str]]:
	return [
		(row.link_doctype, row.link_name)
		for row in (doc.get("links") or [])
		if row.get("link_doctype") and row.get("link_name")
	]


def _is_user_owned_shared_doc(doc, user: str) -> bool:
	fields = USER_OWNED_SHARED_DOCTYPES.get(getattr(doc, "doctype", None))
	if not fields:
		return False
	for field in fields:
		value = doc.get("name") if field == "name" else doc.get(field)
		if value and value == user:
			return True
	return False


def _user_owned_shared_condition_sql(doctype: str, user: str) -> str:
	table = _table(doctype)
	user_esc = frappe.db.escape(user)
	fields = USER_OWNED_SHARED_DOCTYPES.get(doctype) or ("name",)
	conditions = []
	for field in fields:
		if field == "name":
			conditions.append(f"{table}.`name` = {user_esc}")
		else:
			conditions.append(f"{table}.`{field}` = {user_esc}")
	return "(" + " or ".join(conditions) + ")"


# ---------------------------------------------------------------------------
# Classification
# ---------------------------------------------------------------------------


def classify_doctype(doctype: str) -> str | None:
	"""Return the tenancy category of ``doctype`` or ``None`` when unknown."""
	if not doctype:
		return None
	if frappe.db.exists("DocType", doctype):
		if frappe.get_meta(doctype).istable:
			return "child"
	if doctype in PLATFORM_ONLY_DOCTYPES:
		return "platform"
	if doctype in FACILITY_DIRECT_DOCTYPES:
		return "company"
	if doctype in FACILITY_RESTRICTED_DOCTYPES:
		return "restricted"
	if doctype in FACILITY_CONTACT_DOCTYPES:
		return "contact"
	if doctype in FACILITY_SYSTEM_DOCTYPES:
		return "system"
	if doctype in FACILITY_LINK_DOCTYPES:
		return "link"
	if doctype in FACILITY_REFERENCE_DOCTYPES:
		return "reference"
	if doctype in FACILITY_OPTIONAL_DOCTYPES:
		return "template"
	if doctype in SHARED_PLATFORM_DOCTYPES:
		return "shared"
	return None


def is_doctype_known(doctype: str) -> bool:
	return classify_doctype(doctype) is not None


# ---------------------------------------------------------------------------
# Document-level accessibility helper used by has_permission/doc events
# ---------------------------------------------------------------------------


def _get_doc_if_exists(doctype: str, name: str):
	# Probe with db.exists first: frappe.get_doc raises via frappe.throw for
	# missing documents, which would leave a stale "not found" message in
	# frappe.message_log even when the caller catches the exception.
	if not doctype or not name or not frappe.db.exists(doctype, name):
		return None
	try:
		return frappe.get_doc(doctype, name)
	except Exception:
		return None


def _is_doc_accessible(doctype: str, name: str, allowed: set[str], depth: int = 0) -> bool:
	if depth > 3 or not doctype or not name:
		return False
	category = classify_doctype(doctype)
	if category is None:
		return False
	if category == "platform":
		return False
	if category == "template":
		if not _supported_companies(doctype, allowed):
			return False
		doc = _get_doc_if_exists(doctype, name)
		if not doc:
			return False
		company = doc.get("company")
		return not company or company in allowed or company in _platform_facilities()
	if category == "shared":
		if doctype in USER_OWNED_SHARED_DOCTYPES:
			doc = _get_doc_if_exists(doctype, name)
			if not doc:
				return False
			return _is_user_owned_shared_doc(doc, frappe.session.user)
		return bool(_supported_companies(doctype, allowed))
	if category != "system" and not _supported_companies(doctype, allowed):
		return False
	if category == "company":
		doc = _get_doc_if_exists(doctype, name)
		if not doc:
			return False
		if _child_scoped_setup_info(doctype):
			companies = _doc_child_companies(doc)
			return not companies or bool(companies.intersection(allowed))
		company = doc.get("company")
		if doctype == "Department" and not company:
			# Root of the Department tree is shared across facilities.
			return True
		return bool(company) and company in allowed and facility_supports_doctype(doctype, company)
	if category == "restricted":
		doc = _get_doc_if_exists(doctype, name)
		if not doc:
			return False
		return _can_access_restricted_master(doc, allowed)
	if category == "system":
		if doctype == "Company":
			return name in allowed
		if doctype == "User":
			target_companies = _get_user_company_permissions(name)
			return bool(target_companies) and target_companies.issubset(allowed)
		if doctype == "User Permission":
			doc = frappe.db.get_value(
				"User Permission", name, ["allow", "for_value", "user"], as_dict=True
			)
			if not doc:
				return False
			if doc.allow == "Company":
				return doc.for_value in allowed
			return _is_doc_accessible(doc.allow, doc.for_value, allowed, depth + 1)
	if category == "contact":
		doc = _get_doc_if_exists(doctype, name)
		if not doc:
			return False
		return _can_access_address_contact(doc, allowed, depth + 1)
	if category == "link":
		doc = _get_doc_if_exists(doctype, name)
		if not doc:
			return False
		return _can_access_link_doc(doc, allowed, depth + 1)
	if category == "reference":
		doc = _get_doc_if_exists(doctype, name)
		if not doc:
			return False
		return _can_access_reference_doc(doc, allowed, depth + 1)
	return False


def _can_access_address_contact(doc, allowed: set[str], depth: int = 0) -> bool:
	owns = doc.get("owner") == frappe.session.user or getattr(doc, "is_new", lambda: False)()
	if doc.doctype == "Contact" and doc.get("address"):
		if not _is_doc_accessible("Address", doc.get("address"), allowed, depth + 1):
			return False
		links = _get_doc_link_pairs(doc)
		return (not links) or all(
			_is_doc_accessible(dt, name, allowed, depth + 1) for dt, name in links
		)
	links = _get_doc_link_pairs(doc)
	if not links:
		return owns
	return all(_is_doc_accessible(dt, name, allowed, depth + 1) for dt, name in links)


def _can_access_link_doc(doc, allowed: set[str], depth: int = 0) -> bool:
	rules = LINK_RULES.get(doc.doctype)
	if not rules:
		return False
	checked_any = False
	for field, target in rules:
		value = doc.get(field)
		if not value:
			continue
		checked_any = True
		if not _is_doc_accessible(target, value, allowed, depth):
			return False
	return checked_any


def _can_access_reference_doc(doc, allowed: set[str], depth: int = 0) -> bool:
	if doc.doctype == "Notification Log":
		return doc.get("for_user") == frappe.session.user or doc.get("owner") == frappe.session.user
	links = _get_reference_links(doc)
	if links:
		return all(_is_doc_accessible(dt, name, allowed, depth) for dt, name in links)
	if doc.doctype in REFERENCE_TYPES_WITH_OWNER_FALLBACK:
		return doc.get("owner") == frappe.session.user or getattr(doc, "is_new", lambda: False)()
	return False


def _get_doc_company_and_allowed(doc, allowed: set[str], depth: int = 0) -> tuple[bool, str | None]:
	category = classify_doctype(doc.doctype)
	if category == "company":
		if _child_scoped_setup_info(doc.doctype):
			companies = _doc_child_companies(doc)
			if not companies:
				return True, None
			matched = companies.intersection(allowed)
			return (
				bool(matched) and facility_supports_doctype(doc.doctype, next(iter(matched))),
				next(iter(matched), None),
			)
		company = doc.get("company")
		return bool(company) and company in allowed and facility_supports_doctype(doc.doctype, company), company
	if category == "system" and doc.doctype == "Company":
		return doc.name in allowed, doc.name
	if category == "restricted":
		ok = _can_access_restricted_master(doc, allowed)
		# Choose a supporting allowed company for module/status purposes.
		return ok, next(iter(_supported_companies(doc.doctype, allowed)), None)
	if category == "child":
		parenttype = doc.get("parenttype")
		parent = doc.get("parent")
		if parenttype and parent:
			ok = _is_doc_accessible(parenttype, parent, allowed, depth + 1)
			return ok, None
		return True, None
	return True, None


def _get_doc_company(doc, allowed: set[str] | None = None, depth: int = 0) -> str | None:
	ok, company = _get_doc_company_and_allowed(doc, allowed or set(), depth)
	if ok and company:
		return company
	# Link docs resolve through their linked target when possible.
	if doc.doctype in FACILITY_LINK_DOCTYPES:
		rules = LINK_RULES.get(doc.doctype) or ()
		for field, target in rules:
			value = doc.get(field)
			if not value:
				continue
			try:
				company = frappe.db.get_value(target, value, "company")
			except Exception:
				company = None
			if company:
				return company
	return None


# ---------------------------------------------------------------------------
# Query conditions
# ---------------------------------------------------------------------------


def _sql_in(values) -> str:
	values = sorted(str(v) for v in values or [])
	if not values:
		return "''"
	return ", ".join(frappe.db.escape(v) for v in values)


def _table(doctype: str) -> str:
	return f"`tab{doctype}`"


def _restricted_criterion_sql(doctype: str, companies: set[str], alias: str | None = None) -> str:
	table = alias or _table(doctype)
	if not companies:
		return "1=0"
	values = _sql_in(companies)
	return (
		f"(ifnull({table}.`restrict_to_companies`, 0) = 0 or exists ("
		"select 1 from `tabCompany Restriction` `hb_cr` "
		f"where `hb_cr`.`parent` = {table}.`name` "
		f"and `hb_cr`.`parenttype` = {frappe.db.escape(doctype)} "
		"and `hb_cr`.`parentfield` = 'allowed_companies' "
		f"and `hb_cr`.`company` in ({values})))"
	)


def _accessible_direct_union_sql(companies: set[str]) -> str:
	"""A derived table of (doctype, name, company) accessible to companies."""
	parts = []
	for company in sorted(companies):
		if not frappe.db.exists("Company", company):
			continue
		modules = get_facility_modules(company)
		company_esc = frappe.db.escape(company)
		parts.append(
			f"select 'Company' as doctype, `name`, `name` as company from `tabCompany` "
			f"where `name` = {company_esc}"
		)
		for doctype in sorted(FACILITY_DIRECT_DOCTYPES):
			if not frappe.db.table_exists(doctype):
				continue
			if not facility_supports_doctype(doctype, company, modules):
				continue
			if _child_scoped_setup_info(doctype):
				parts.append(
					f"select {frappe.db.escape(doctype)} as doctype, `name`, {company_esc} as company "
					f"from {_table(doctype)} `hb_sc_doc` where "
					f"{_child_scope_condition_sql(doctype, '`hb_sc_doc`', {company})}"
				)
			else:
				parts.append(
					f"select {frappe.db.escape(doctype)} as doctype, `name`, {company_esc} as company "
					f"from {_table(doctype)} where `company` = {company_esc}"
				)
		for doctype in sorted(FACILITY_RESTRICTED_DOCTYPES):
			if not frappe.db.table_exists(doctype):
				continue
			if not facility_supports_doctype(doctype, company, modules):
				continue
			parts.append(
				f"select {frappe.db.escape(doctype)} as doctype, `name`, {company_esc} as company "
				f"from {_table(doctype)} where ("
				f"{_restricted_criterion_sql(doctype, {company}, _table(doctype))})"
			)
	if not parts:
		return "select '' as doctype, '' as name, '' as company where 1=0"
	return " union all ".join(parts)


def _dynamic_link_condition_sql(
	table: str,
	doctype_field: str,
	name_field: str,
	companies: set[str],
	targets: tuple[str, ...],
) -> str:
	if not targets:
		return "1=1"
	values = _sql_in(companies)
	conditions = []
	for target in targets:
		category = classify_doctype(target)
		if not companies:
			continue
		if category == "shared":
			conditions.append(
				f"({table}.`{doctype_field}` = {frappe.db.escape(target)} and ifnull({table}.`{name_field}`, '') != '')"
			)
		elif category == "company":
			if _child_scoped_setup_info(target):
				conditions.append(
					f"({table}.`{doctype_field}` = {frappe.db.escape(target)} and exists ("
					f"select 1 from {_table(target)} `hb_dl_c` where `hb_dl_c`.`name` = {table}.`{name_field}` "
					f"and {_child_scope_condition_sql(target, '`hb_dl_c`', companies)}))"
				)
			else:
				conditions.append(
					f"({table}.`{doctype_field}` = {frappe.db.escape(target)} and {table}.`{name_field}` in "
					f"(select `name` from {_table(target)} where ifnull(`company`, '') in ({values})))"
				)
		elif category == "restricted":
			conditions.append(
				f"({table}.`{doctype_field}` = {frappe.db.escape(target)} and exists ("
				f"select 1 from {_table(target)} `hb_dl_t` where `hb_dl_t`.`name` = {table}.`{name_field}` "
				f"and {_restricted_criterion_sql(target, companies, '`hb_dl_t`')}))"
			)
		elif category == "system" and target == "Company":
			conditions.append(
				f"({table}.`{doctype_field}` = 'Company' and {table}.`{name_field}` in ({values}))"
			)
	if not conditions:
		return "1=0"
	return (
		f"(ifnull({table}.`{doctype_field}`, '') = '' or "
		+ " or ".join(conditions)
		+ ")"
	)


def _link_value_accessible_sql(
	name_expr: str,
	target: str,
	companies: set[str],
	depth: int = 0,
	counter: list[int] | None = None,
) -> str:
	"""SQL condition that the referenced value exists and is accessible."""
	if not target or not companies or depth > 3:
		return "1=0"
	category = classify_doctype(target)
	if category in (None, "child"):
		return "1=0"
	if category == "shared":
		if not _supported_companies(target, companies):
			return "1=0"
		enabled = get_enabled_modules_for_companies(companies)
		if not facility_supports_doctype_for_modules(target, enabled):
			return "1=0"
		meta = frappe.get_meta(target)
		if meta.get_field("module"):
			table = _table(target)
			blocked_modules = set(SELECTABLE_MODULE_SET) | set(NON_SELECTABLE_BUSINESS_MODULES)
			return (
				f"exists (select 1 from {table} `hb_ls_t` where `hb_ls_t`.`name` = {name_expr} "
				f"and (ifnull(`hb_ls_t`.`module`, '') not in ({_sql_in(blocked_modules)}) "
				f"or `hb_ls_t`.`module` in ({_sql_in(enabled)})))"
			)
		return f"exists (select 1 from {_table(target)} `hb_ls_t` where `hb_ls_t`.`name` = {name_expr})"
	if category == "company":
		supported = _supported_companies(target, companies)
		if not supported:
			return "1=0"
		if _child_scoped_setup_info(target):
			return (
				f"exists (select 1 from {_table(target)} `hb_lc_t` where `hb_lc_t`.`name` = {name_expr} "
				f"and {_child_scope_condition_sql(target, '`hb_lc_t`', supported)})"
			)
		return (
			f"{name_expr} in (select `name` from {_table(target)} where "
			f"ifnull(`company`, '') in ({_sql_in(supported)}))"
		)
	if category == "restricted":
		supported = _supported_companies(target, companies)
		if not supported:
			return "1=0"
		if counter is None:
			counter = [0]
		counter[0] += 1
		alias = f"`hb_lr_t{counter[0]}`"
		return (
			f"exists (select 1 from {_table(target)} {alias} where {alias}.`name` = {name_expr} "
			f"and {_restricted_criterion_sql(target, supported, alias)})"
		)
	if category == "system" and target == "Company":
		return f"{name_expr} in ({_sql_in(companies)})"
	if category == "system" and target == "User":
		return _user_ownership_condition_sql(name_expr, companies)
	if category == "contact":
		user = frappe.db.escape(frappe.session.user)
		return (
			f"exists (select 1 from {_table(target)} `hb_lc_t` where `hb_lc_t`.`name` = {name_expr} "
			f"and (`hb_lc_t`.`owner` = {user} or exists (select 1 from `tabDynamic Link` `hb_lc_dl` "
			f"join ({_accessible_direct_union_sql(companies)}) `hb_lc_c` "
			"on `hb_lc_c`.`doctype` = `hb_lc_dl`.`link_doctype` and `hb_lc_c`.`name` = `hb_lc_dl`.`link_name` "
			f"where `hb_lc_dl`.`parent` = `hb_lc_t`.`name` and `hb_lc_dl`.`parenttype` = {frappe.db.escape(target)})))"
		)
	if category == "link":
		rules = LINK_RULES.get(target)
		if not rules:
			return "1=0"
		if counter is None:
			counter = [0]
		counter[0] += 1
		alias = f"`hb_ll_t{counter[0]}`"
		field_conditions = []
		non_empty = []
		for field, next_target in rules:
			field_ref = f"{alias}.`{field}`"
			non_empty.append(f"ifnull({field_ref}, '') != ''")
			field_conditions.append(
				f"(ifnull({field_ref}, '') = '' or "
				f"{_link_value_accessible_sql(field_ref, next_target, companies, depth + 1, counter)})"
			)
		return (
			f"exists (select 1 from {_table(target)} {alias} where {alias}.`name` = {name_expr} "
			f"and {' and '.join(field_conditions)} and ({' or '.join(non_empty)}))"
		)
	return "1=0"


def _link_path_condition_sql(table: str, doctype: str, companies: set[str]) -> str:
	rules = LINK_RULES.get(doctype)
	if not rules:
		return "1=0"
	conditions = []
	non_empty = []
	counter = [0]
	for field, target in rules:
		field_ref = f"{table}.`{field}`"
		non_empty.append(f"ifnull({field_ref}, '') != ''")
		conditions.append(
			f"(ifnull({field_ref}, '') = '' or "
			f"{_link_value_accessible_sql(field_ref, target, companies, 0, counter)})"
		)
	return (
		"(" + " and ".join(conditions) + " and (" + " or ".join(non_empty) + "))"
	)


def _user_ownership_condition_sql(name_expr: str, companies: set[str]) -> str:
	values = _sql_in(companies)
	return (
		f"({name_expr} in (select `up`.`user` from `tabUser Permission` `up` "
		f"where `up`.`allow` = 'Company' and `up`.`for_value` in ({values})) "
		f"and not exists (select 1 from `tabUser Permission` `up2` "
		f"where `up2`.`user` = {name_expr} and `up2`.`allow` = 'Company' "
		f"and `up2`.`for_value` not in ({values})))"
	)


def _reference_condition_sql(
	table: str, doctype: str, user: str, companies: set[str]
) -> str:
	meta = frappe.get_meta(doctype)
	union = _accessible_direct_union_sql(companies)
	owner = frappe.db.escape(user)
	conditions = []
	seen = set()
	for dt_field, name_field in REFERENCE_FIELD_PAIRS:
		if (dt_field, name_field) in seen:
			continue
		seen.add((dt_field, name_field))
		if not (meta.get_field(dt_field) and meta.get_field(name_field)):
			continue
		conditions.append(
			f"exists (select 1 from ({union}) `hb_ref` "
			f"where `hb_ref`.`doctype` = {table}.`{dt_field}` "
			f"and `hb_ref`.`name` = {table}.`{name_field}`)"
		)
	if not conditions:
		conditions.append("1=0")
	return f"({table}.`owner` = {owner} or " + " or ".join(conditions) + ")"


def _contact_condition_sql(table: str, doctype: str, user: str, companies: set[str]) -> str:
	union = _accessible_direct_union_sql(companies)
	# Contacts can also be linked to restricted masters. Build a union that
	# includes those under the same company restriction rules.
	dt_esc = frappe.db.escape(doctype)
	return (
		f"({table}.`owner` = {frappe.db.escape(user)} or exists ("
		"select 1 from `tabDynamic Link` `hb_dl` "
		"join (" + union + ") `hb_c` on `hb_c`.`doctype` = `hb_dl`.`link_doctype` "
		"and `hb_c`.`name` = `hb_dl`.`link_name` "
		f"where `hb_dl`.`parent` = {table}.`name` and `hb_dl`.`parenttype` = {dt_esc}))"
	)


def _shared_module_condition_sql(doctype: str, enabled_modules: set[str]) -> str | None:
	if not facility_supports_doctype_for_modules(doctype, enabled_modules):
		return "1=0"
	meta = frappe.get_meta(doctype)
	if not meta.get_field("module"):
		return None
	table = _table(doctype)
	blocked_modules = set(SELECTABLE_MODULE_SET) | set(NON_SELECTABLE_BUSINESS_MODULES)
	blocked = _sql_in(blocked_modules)
	enabled = _sql_in(enabled_modules)
	return (
		f"(ifnull({table}.`module`, '') not in ({blocked}) "
		f"or {table}.`module` in ({enabled}))"
	)


def get_permission_query_conditions(user=None, doctype=None):
	if not user:
		user = frappe.session.user
	if not user or user == "Guest":
		return None
	if is_platform_admin(user):
		return None
	if not doctype:
		return None

	category = classify_doctype(doctype)
	if category is None:
		return "1=0"
	if category == "child":
		return None
	if category == "platform":
		return "1=0"
	if category == "shared" and doctype in USER_OWNED_SHARED_DOCTYPES:
		return _user_owned_shared_condition_sql(doctype, user)

	allowed = get_allowed_companies(user) or set()
	active_allowed = _supported_companies(doctype, allowed)
	table = _table(doctype)
	enabled_modules = get_user_enabled_modules(user)

	if not allowed:
		if doctype == "User":
			return f"`tabUser`.`name` = {frappe.db.escape(user)}"
		if doctype == "User Permission":
			return f"`tabUser Permission`.`user` = {frappe.db.escape(user)}"
		if category == "shared":
			meta = frappe.get_meta(doctype)
			if meta.module in SELECTABLE_MODULE_SET:
				return "1=0"
			return _shared_module_condition_sql(doctype, set()) or None
		return "1=0"

	if category == "shared":
		if frappe.get_meta(doctype).module in SELECTABLE_MODULE_SET and not active_allowed:
			return "1=0"
		return _shared_module_condition_sql(doctype, enabled_modules)

	if not active_allowed:
		return "1=0"

	if category == "template":
		platform_cond = ""
		if platform_facilities := _platform_facilities():
			platform_cond = f" or {table}.`company` in ({_sql_in(platform_facilities)})"
		return (
			f"(ifnull({table}.`company`, '') = '' or "
			f"{table}.`company` in ({_sql_in(active_allowed)}){platform_cond})"
		)

	if doctype == "Company":
		return f"`tabCompany`.`name` in ({_sql_in(allowed)})"

	if category == "company":
		if _child_scoped_setup_info(doctype):
			return _child_scope_condition_sql(doctype, table, active_allowed)
		return f"ifnull(`tab{doctype}`.`company`, '') in ({_sql_in(active_allowed)})"

	if category == "restricted":
		return _restricted_criterion_sql(doctype, active_allowed)

	if category == "contact":
		return _contact_condition_sql(table, doctype, user, active_allowed)

	if category == "link":
		return _link_path_condition_sql(table, doctype, active_allowed)

	if category == "reference":
		condition = _reference_condition_sql(table, doctype, user, active_allowed)
		if doctype == "Notification Log":
			condition = (
				f"({condition} or {table}.`for_user` = {frappe.db.escape(user)})"
			)
		return condition

	if doctype == "User":
		if is_facility_admin(user):
			own = frappe.db.escape(user)
			company_cond = _user_ownership_condition_sql("`tabUser`.`name`", allowed)
			return f"(`tabUser`.`name` = {own} or ({company_cond}))"
		return f"`tabUser`.`name` = {frappe.db.escape(user)}"

	if doctype == "User Permission":
		if not is_facility_admin(user):
			return f"`tabUser Permission`.`user` = {frappe.db.escape(user)}"
		own = frappe.db.escape(user)
		return (
			f"(`tabUser Permission`.`user` = {own} or "
			f"(`tabUser Permission`.`allow` = 'Company' and "
			f"`tabUser Permission`.`for_value` in ({_sql_in(allowed)})))"
		)

	return "1=0"


# ---------------------------------------------------------------------------
# Document permission checks
# ---------------------------------------------------------------------------


def _has_document_permission(doc, ptype: str | None, user: str) -> bool:
	if not user or user == "Guest":
		return True
	if is_platform_admin(user):
		return True
	category = classify_doctype(doc.doctype)
	if category is None:
		return False
	if category == "child":
		return True
	if category == "platform":
		return False

	allowed = get_allowed_companies(user) or set()
	ptype = ptype or "read"

	# A facility user's own User record remains reachable even when they have
	# no active facility membership, so they can see their own profile.
	if doc.doctype == "User" and doc.name == user:
		return True

	if category == "shared" and doc.doctype in USER_OWNED_SHARED_DOCTYPES:
		if not allowed:
			return False
		if doc.is_new():
			return True
		return _is_user_owned_shared_doc(doc, user)

	if category == "template":
		if not allowed or not _supported_companies(doc.doctype, allowed):
			return False
		company = doc.get("company")
		platform_facilities = _platform_facilities()
		if ptype in WRITE_PTYPES:
			if not is_facility_admin(user):
				return False
			if doc.is_new():
				return True
			return bool(company) and company in allowed
		return not company or company in allowed or company in platform_facilities

	if not allowed:
		if category == "shared" and ptype in READ_PTYPES:
			if not facility_supports_doctype_for_modules(doc.doctype, set()):
				return False
			if not facility_supports_module(doc.get("module"), set()):
				return False
			return True
		return False

	if category == "shared":
		if not _supported_companies(doc.doctype, allowed):
			return False
		module = doc.get("module")
		if module and not facility_supports_module(module, get_user_enabled_modules(user)):
			return False
		if ptype in WRITE_PTYPES and doc.doctype not in FACILITY_MANAGEABLE_SHARED_DOCTYPES:
			return False
		return True

	if not _supported_companies(doc.doctype, allowed):
		return False

	if category == "company":
		if _child_scoped_setup_info(doc.doctype):
			companies = _doc_child_companies(doc)
			if doc.is_new():
				if not companies:
					return doc.doctype == "Fiscal Year" and bool(allowed)
				return companies.issubset(allowed) and bool(allowed)
			if ptype in WRITE_PTYPES:
				return (
					bool(companies)
					and companies.issubset(allowed)
					and bool(_supported_companies(doc.doctype, allowed))
				)
			return not companies or bool(companies.intersection(allowed))
		company = doc.get("company")
		if not company:
			# New unsaved direct docs get stamped during validate.
			return doc.is_new() and bool(allowed)
		if company not in allowed:
			return False
		if not facility_supports_doctype(doc.doctype, company):
			return False
		return True

	if category == "restricted":
		if doc.is_new():
			return bool(allowed)
		if ptype in WRITE_PTYPES:
			return _can_write_restricted_master(doc, allowed)
		return _can_access_restricted_master(doc, allowed)

	if category == "contact":
		return _can_access_address_contact(doc, allowed)

	if category == "link":
		rules = LINK_RULES.get(doc.doctype) or ()
		if doc.is_new() and not any(doc.get(field) for field, _target in rules):
			return True
		return _can_access_link_doc(doc, allowed)

	if category == "reference":
		return _can_access_reference_doc(doc, allowed)

	if category == "system":
		if doc.doctype == "Company":
			if doc.is_new():
				return False
			return doc.name in allowed
		if doc.doctype == "User":
			if doc.is_new():
				return is_facility_admin(user)
			return _user_can_manage_target_user(user, doc.name, allowed)
		if doc.doctype == "User Permission":
			if doc.get("user") == user:
				return True
			if not is_facility_admin(user):
				return False
			if doc.get("user") and not _user_can_manage_target_user(user, doc.get("user"), allowed):
				return False
			if doc.get("allow") == "Company":
				return doc.get("for_value") in allowed
			if doc.get("allow") and doc.get("for_value"):
				return _is_doc_accessible(doc.get("allow"), doc.get("for_value"), allowed)
			return True
	return False


def has_permission(doc=None, ptype=None, user=None, debug=False):
	if not user:
		user = frappe.session.user
	if not user or user == "Guest":
		return True
	if is_platform_admin(user):
		return True
	if doc is None:
		return True
	if isinstance(doc, str):
		try:
			doc = frappe.get_doc(doc.doctype, doc.name) if hasattr(doc, "doctype") else None
		except Exception:
			doc = None
	if doc is None:
		return True
	return _has_document_permission(doc, ptype, user)


# ---------------------------------------------------------------------------
# Document events (validate/after_insert)
# ---------------------------------------------------------------------------


def _should_skip_policy(doc) -> bool:
	if getattr(frappe.flags, "healthbuk_skip_policy", False):
		return True
	if getattr(frappe.flags, "in_install", False) or getattr(frappe.flags, "in_migrate", False):
		return True
	if getattr(frappe.flags, "in_patch", False):
		return True
	if frappe.session.user == "Guest":
		return True
	return False


def _get_link_specs(meta):
	specs = []
	try:
		for field in meta.get_link_fields():
			if field.options:
				specs.append((field.fieldname, field.options))
		for field in meta.get_dynamic_link_fields():
			specs.append((field.fieldname, field.options))
	except Exception:
		pass
	return specs


def _validate_links(doc, allowed: set[str], depth: int = 0):
	if depth > 2:
		return
	meta = frappe.get_meta(doc.doctype)
	for fieldname, target in _get_link_specs(meta):
		value = doc.get(fieldname)
		if not value or not isinstance(value, str):
			continue
		# Dynamic Link stores the doctype in the field named by options.
		if fieldname in {f.fieldname for f in meta.get_dynamic_link_fields()}:
			target = doc.get(target) if target else None
			if not target:
				continue
		if target == "DocType":
			continue
		category = classify_doctype(target)
		if category not in ("company", "restricted", "system", "contact", "link", "template"):
			continue
		if target == "User" and value == frappe.session.user:
			continue
		if category == "system" and target == "User" and is_facility_admin():
			if _user_can_manage_target_user(frappe.session.user, value, allowed):
				continue
		if not _is_doc_accessible(target, value, allowed, depth + 1):
			frappe.throw(
				_("You cannot link {0} {1} from another facility.").format(_(target), value),
				frappe.PermissionError,
			)
	for table_field in meta.get_table_fields():
		child_doctype = table_field.options
		if not child_doctype or not frappe.db.exists("DocType", child_doctype):
			continue
		for row in doc.get(table_field.fieldname) or []:
			_validate_links(row, allowed, depth + 1)


def validate_facility_admin_fields(doc, method=None):
	if doc.doctype != "Company":
		return
	email = (doc.get("facility_admin_email") or "").strip().lower()
	name = (doc.get("facility_admin_name") or "").strip()
	if name and not email:
		frappe.throw(
			_("Facility Admin Email is required when Facility Admin Name is set."),
			frappe.ValidationError,
		)
	if email:
		from frappe.utils import validate_email_address

		try:
			validate_email_address(email, throw=True)
		except Exception:
			frappe.throw(_("Enter a valid Facility Admin Email."), frappe.ValidationError)
		doc.set("facility_admin_email", email)
	password = doc.get("facility_admin_password")
	if password and not doc.is_dummy_password(password):
		if not email:
			frappe.throw(
				_("Facility Admin Email is required when an Admin Password is set."),
				frappe.ValidationError,
			)
		# Stash the plain password before Frappe stores it in __Auth and masks it.
		doc.flags.healthbuk_facility_admin_password = password


def validate_facility_user_limit_fields(doc):
	if doc.doctype != "Company":
		return
	enabled = bool(cint(doc.get("enable_user_limit")))
	doc.set("enable_user_limit", 1 if enabled else 0)
	if not enabled:
		doc.set("max_users", 0)
		return
	doc.set("max_users", max(1, cint(doc.get("max_users"))))


def _facility_default_account_users(company: str) -> set[str]:
	info = frappe.db.get_value(
		"Company", company, ["facility_admin_email", "integration_user"], as_dict=True
	)
	if not info:
		return set()
	excluded = set()
	admin_email = (info.get("facility_admin_email") or "").strip().lower()
	if admin_email:
		admin_user = frappe.db.get_value("User", {"email": admin_email}, "name")
		if admin_user:
			excluded.add(admin_user)
	if info.get("integration_user"):
		excluded.add(info.get("integration_user"))
	return excluded


def _count_facility_users(company: str, exclude_user: str | None = None) -> int:
	rows = frappe.get_all(
		"User Permission",
		filters={"allow": "Company", "for_value": company},
		fields=["user", "applicable_for"],
		ignore_permissions=True,
	)
	users = {
		row.user
		for row in rows
		if row.user
		and (not row.applicable_for or row.applicable_for in ("Company", "User Permission"))
	}
	users -= _facility_default_account_users(company)
	users.discard("Administrator")
	users.discard("Guest")
	if exclude_user:
		users.discard(exclude_user)
	if not users:
		return 0
	user_rows = frappe.get_all(
		"User",
		filters={"name": ("in", sorted(users)), "enabled": 1},
		fields=["name", "user_type"],
		ignore_permissions=True,
	)
	users = {row.name for row in user_rows if row.user_type != "Website User"}
	if not users:
		return 0
	platform_roles = frappe.get_all(
		"Has Role",
		filters={
			"parent": ("in", sorted(users)),
			"parenttype": "User",
			"role": ("in", [SUPERADMIN_ROLE, "System Manager"]),
		},
		pluck="parent",
		ignore_permissions=True,
	)
	return len(users - set(platform_roles))


def _enforce_facility_user_limit(doc, companies: set[str]):
	enabled = doc.get("enabled")
	if enabled is None:
		enabled = 1
	if not cint(enabled):
		return
	if not doc.is_new():
		previous = doc.get_doc_before_save()
		if previous and previous.get("enabled"):
			return
	exclude_user = None if doc.is_new() else doc.name
	for company in sorted(companies):
		info = frappe.db.get_value(
			"Company", company, ["enable_user_limit", "max_users"], as_dict=True
		)
		if not info or not cint(info.get("enable_user_limit")):
			continue
		max_users = max(1, cint(info.get("max_users")))
		current = _count_facility_users(company, exclude_user=exclude_user)
		if current >= max_users:
			frappe.throw(
				_(
					"User limit reached for {0}. This facility can add at most {1} user(s) "
					"in addition to its setup accounts."
				).format(frappe.bold(company), max_users),
				frappe.ValidationError,
			)


def copy_platform_designations(company: str):
	"""Seed a facility with copies of the platform's default Designations."""
	if not company or frappe.db.exists("Designation", {"company": company}):
		return
	platform = frappe.db.get_value("Company", {"is_platform_facility": 1}, "name")
	if not platform or platform == company:
		return
	abbr = frappe.db.get_value("Company", company, "abbr")
	if not abbr:
		return
	rows = frappe.get_all(
		"Designation",
		filters={"company": platform},
		fields=["designation_name", "description"],
		ignore_permissions=True,
	)
	from frappe.utils import now

	timestamp = now()
	owner = frappe.session.user or "Administrator"
	values = []
	for idx, row in enumerate(rows, start=1):
		name = f"{row.designation_name} - {abbr}"
		if frappe.db.exists("Designation", name):
			continue
		values.append(
			(
				name,
				timestamp,
				timestamp,
				owner,
				owner,
				0,
				idx,
				company,
				row.designation_name,
				row.description,
			)
		)
	if values:
		frappe.db.bulk_insert(
			"Designation",
			[
				"name",
				"creation",
				"modified",
				"modified_by",
				"owner",
				"docstatus",
				"idx",
				"company",
				"designation_name",
				"description",
			],
			values,
			ignore_duplicates=True,
		)
		frappe.clear_cache(doctype="Designation")


def seed_facility_designations(doc, method=None):
	if doc.doctype != "Company" or doc.get("is_platform_facility"):
		return
	if not getattr(doc.flags, "in_insert", False):
		return
	copy_platform_designations(doc.name)


def cleanup_facility_links_on_company_trash(doc, method=None):
	"""Drop facility-owned records that link back to a Company being deleted.

	``seed_facility_designations`` and ``ensure_facility_parties`` attach records
	to a facility, and their Link fields point at the Company.  ``Company.on_trash``
	runs before the link check, so clearing them here is what keeps a facility
	deletable instead of raising ``LinkExistsError``.
	"""
	if getattr(doc, "doctype", None) != "Company":
		return
	company = doc.name

	# Seeded Designation copies belong to the facility and are named after its abbr.
	frappe.db.delete("Designation", {"company": company})

	# Company Restriction is a child table whose ``company`` links to Company.
	restrictions = frappe.get_all(
		"Company Restriction",
		filters={"company": company},
		fields=["parent", "parenttype"],
		limit_page_length=0,
		ignore_permissions=True,
	)
	frappe.db.delete("Company Restriction", {"company": company})

	for parenttype, parent in {(row.parenttype, row.parent) for row in restrictions}:
		# A master scoped only to the departing facility has no allowed company
		# left, so remove it rather than leave an unreachable record behind.
		if not frappe.db.get_value(parenttype, parent, "restrict_to_companies"):
			continue
		if frappe.db.exists("Company Restriction", {"parent": parent, "parenttype": parenttype}):
			continue
		try:
			frappe.delete_doc(parenttype, parent, ignore_permissions=True)
		except frappe.LinkExistsError:
			# Still referenced by transactions; keep it instead of blocking deletion.
			pass


def _ensure_facility_admin_roles(user: str):
	doc = frappe.get_doc("User", user)
	existing_roles = {row.role for row in (doc.get("roles") or []) if row.get("role")}
	added = [
		role
		for role in (FACILITY_ADMIN_ROLE, FACILITY_USER_ROLE)
		if role not in existing_roles
	]
	if not added:
		return
	for role in added:
		doc.append("roles", {"role": role})
	doc.flags.ignore_permissions = True
	doc.flags.ignore_validate = True
	doc.save(ignore_permissions=True)


def _ensure_user_roles(user: str, roles: set[str]):
	if not roles:
		return
	doc = frappe.get_doc("User", user)
	existing_roles = {row.role for row in (doc.get("roles") or []) if row.get("role")}
	added = []
	for role in sorted(roles):
		if role in existing_roles or not frappe.db.exists("Role", role):
			continue
		doc.append("roles", {"role": role})
		added.append(role)
	if not added:
		return
	doc.flags.ignore_permissions = True
	doc.flags.ignore_validate = True
	previous_skip = getattr(frappe.flags, "healthbuk_skip_policy", False)
	frappe.flags.healthbuk_skip_policy = True
	try:
		doc.save(ignore_permissions=True)
	finally:
		frappe.flags.healthbuk_skip_policy = previous_skip
	try:
		frappe.cache.hdel("roles", user)
		frappe.clear_cache(user=user)
	except Exception:
		pass


def sync_user_facility_module_roles(user: str | None = None, method=None):
	"""Give a facility user the standard ERPNext roles for enabled modules."""
	if not user or user in ("Guest", "Administrator"):
		return
	roles = set(frappe.get_roles(user))
	if is_platform_admin(user):
		# Business DocTypes use standard DocPerm, so platform administrators
		# need the full set of standard business roles to keep full access.
		platform_roles = {
			role for role in FACILITY_ROLE_CEILING if role not in FACILITY_ROLES
		}
		_ensure_user_roles(user, platform_roles)
		return
	is_admin = FACILITY_ADMIN_ROLE in roles
	is_user = FACILITY_USER_ROLE in roles
	if not (is_admin or is_user):
		return
	modules = get_user_enabled_modules(user)
	required = get_required_module_roles(modules, is_admin, is_user)
	_ensure_user_roles(user, required)


def sync_user_module_roles_from_permission(doc, method=None):
	if getattr(doc, "doctype", None) != "User Permission":
		return
	if not doc.get("user"):
		return
	sync_user_facility_module_roles(doc.get("user"))


def sync_company_module_roles(doc, method=None):
	if getattr(doc, "doctype", None) != "Company":
		return
	if not getattr(doc.flags, "healthbuk_modules_changed", False):
		return
	users = frappe.get_all(
		"User Permission",
		filters={"allow": "Company", "for_value": doc.name},
		pluck="user",
		distinct=True,
		ignore_permissions=True,
	)
	for user in users:
		sync_user_facility_module_roles(user)


def sync_all_facility_module_roles():
	users = frappe.get_all(
		"User Permission",
		filters={"allow": "Company"},
		pluck="user",
		distinct=True,
		ignore_permissions=True,
	)
	for user in users:
		sync_user_facility_module_roles(user)


def assign_facility_admin(doc, method=None):
	"""Create or promote a facility admin when a Facility is created/updated."""
	if doc.doctype != "Company":
		return
	email = (doc.get("facility_admin_email") or "").strip().lower()
	if not email:
		return
	previous = doc.get_doc_before_save()
	password = getattr(doc.flags, "healthbuk_facility_admin_password", None)
	if (
		not getattr(doc.flags, "in_insert", False)
		and previous
		and (previous.get("facility_admin_email") or "").strip().lower() == email
		and not password
	):
		return
	if not is_platform_admin(frappe.session.user):
		frappe.throw(
			_("Only the CashBuk superadmin can assign a Facility Admin."),
			frappe.PermissionError,
		)

	admin_name = (doc.get("facility_admin_name") or "").strip()
	if not admin_name:
		admin_name = email.split("@", 1)[0].replace(".", " ").replace("_", " ").title()

	user = frappe.db.get_value("User", {"email": email}, "name")
	if not user:
		user = frappe.db.get_value("User", email, "name")
	if user:
		if (
			user in ("Administrator", "Guest")
			or is_platform_admin(user)
			or set(frappe.get_roles(user)).intersection(FORBIDDEN_FACILITY_ROLES)
		):
			frappe.throw(
				_("Cannot add a platform administrator as a Facility Admin."),
				frappe.ValidationError,
			)
		other_facilities = _get_user_company_permissions(user) - {doc.name}
		if other_facilities:
			frappe.throw(
				_("User {0} already belongs to another facility.").format(email),
				frappe.ValidationError,
			)
		_ensure_facility_admin_roles(user)
		if password:
			from frappe.utils.password import update_password

			update_password(user=user, pwd=password)
	else:
		user_doc = frappe.get_doc(
			{
				"doctype": "User",
				"email": email,
				"first_name": admin_name,
				"enabled": 1,
				"send_welcome_email": 0 if password else 1,
				"user_type": "System User",
				"roles": [
					{"role": FACILITY_ADMIN_ROLE},
					{"role": FACILITY_USER_ROLE},
				],
				**({"new_password": password} if password else {}),
			}
		)
		user_doc.flags.ignore_permissions = True
		user_doc.insert()
		user = user_doc.name

	from frappe.permissions import add_user_permission

	previous_skip = getattr(frappe.flags, "healthbuk_skip_policy", False)
	frappe.flags.healthbuk_skip_policy = True
	try:
		add_user_permission(
			"Company",
			doc.name,
			user,
			ignore_permissions=True,
			is_default=1,
		)
	finally:
		frappe.flags.healthbuk_skip_policy = previous_skip

	frappe.defaults.set_user_default("company", doc.name, user=user)
	frappe.cache.hdel("user_permissions", user)
	frappe.cache.hdel("bootinfo", user)
	clear_module_cache()
	sync_user_facility_module_roles(user)
	if password:
		from frappe.utils.password import remove_encrypted_password

		remove_encrypted_password("Company", doc.name, "facility_admin_password")
		frappe.db.set_value(
			"Company",
			doc.name,
			"facility_admin_password",
			None,
			update_modified=False,
		)
		doc.set("facility_admin_password", None)
		doc.flags.healthbuk_facility_admin_password = None


def _validate_child_scoped_setup_doc(doc, allowed: set[str], user: str):
	"""Validate Fiscal Year/Mode of Payment through their existing child tables."""
	fieldname, _child_doctype = FACILITY_CHILD_SCOPED_SETUP_DOCTYPES[doc.doctype]
	companies = _doc_child_companies(doc)
	if doc.is_new():
		if not companies:
			if doc.doctype == "Fiscal Year":
				company = get_default_company_for_user(user)
				if not company or company not in allowed:
					company = next(iter(sorted(allowed)), None)
				if not company:
					frappe.throw(
						_("Select one of your facility's records."), frappe.PermissionError
					)
				doc.append(fieldname, {"company": company})
				companies = {company}
			else:
				frappe.throw(_("Select one of your facility's records."), frappe.PermissionError)
		elif not companies.issubset(allowed):
			frappe.throw(_("Select one of your facility's records."), frappe.PermissionError)
	else:
		previous = doc.get_doc_before_save()
		previous_companies = _doc_child_companies(previous) if previous else set()
		if previous and not previous_companies:
			frappe.throw(
				_("Platform setup records are managed by the CashBuk superadmin."),
				frappe.PermissionError,
			)
		if previous and not previous_companies.issubset(allowed):
			frappe.throw(_("You do not have access to this facility."), frappe.PermissionError)
		if not companies or not companies.issubset(allowed):
			frappe.throw(_("Select one of your facility's records."), frappe.PermissionError)
	_validate_links(doc, allowed)


def validate_document_policy(doc, method=None):
	if _should_skip_policy(doc):
		return
	if doc.doctype == "Company":
		validate_facility_admin_fields(doc)
		validate_facility_user_limit_fields(doc)
	user = frappe.session.user
	if is_platform_admin(user):
		return
	category = classify_doctype(doc.doctype)
	if category is None:
		frappe.throw(
			_("This record type is not available to facility users."), frappe.PermissionError
		)
	if category == "child":
		return
	if category == "platform":
		# Framework authentication/system logs are written internally with
		# ignore_permissions (external API writes cannot set this flag).
		if doc.flags.ignore_permissions:
			return
		frappe.throw(
			_("This system record is managed by the CashBuk superadmin."),
			frappe.PermissionError,
		)
	allowed = get_allowed_companies(user) or set()
	if not allowed:
		frappe.throw(_("You do not have access to any facility."), frappe.PermissionError)

	if category == "template":
		if not _supported_companies(doc.doctype, allowed):
			frappe.throw(_("This module is disabled for your facility."), frappe.PermissionError)
		if not is_facility_admin(user):
			frappe.throw(
				_("Only the CashBuk superadmin or Facility Admin can manage templates."),
				frappe.PermissionError,
			)
		if doc.is_new():
			company = doc.get("company") or get_default_company_for_user(user)
			if not company or company not in allowed:
				frappe.throw(
					_("Select one of your facility's records."), frappe.PermissionError
				)
			doc.set("company", company)
		else:
			previous = doc.get_doc_before_save()
			if previous:
				if (previous.get("company") or "") != (doc.get("company") or ""):
					frappe.throw(
						_("The facility of a template cannot be changed after creation."),
						frappe.PermissionError,
					)
				if previous.get("company") not in allowed:
					frappe.throw(
						_("Platform templates are managed by the CashBuk superadmin."),
						frappe.PermissionError,
					)
			elif doc.get("company") not in allowed:
				frappe.throw(
					_("Platform templates are managed by the CashBuk superadmin."),
					frappe.PermissionError,
				)
		_validate_links(doc, allowed)
		return

	if category == "shared":
		# Internal framework records (for example Notification Settings created by
		# User.after_insert) are written with ignore_permissions; direct API writes
		# are still denied by has_permission and the request guards.
		if doc.flags.ignore_permissions:
			return
		if doc.doctype in USER_OWNED_SHARED_DOCTYPES:
			fields = USER_OWNED_SHARED_DOCTYPES[doc.doctype]
			if doc.is_new():
				for field in fields:
					if field == "name":
						if doc.get("name") and doc.get("name") != user:
							frappe.throw(
								_("You can only create your own preference record."),
								frappe.PermissionError,
							)
						if not doc.get("name"):
							doc.name = user
					else:
						value = doc.get(field)
						if value and value != user:
							frappe.throw(
								_("You can only create your own preference record."),
								frappe.PermissionError,
							)
						doc.set(field, user)
				return
			if not _is_user_owned_shared_doc(doc, user):
				frappe.throw(
					_("You can only manage your own preference record."),
					frappe.PermissionError,
				)
			previous = doc.get_doc_before_save()
			if previous:
				for field in fields:
					if field == "name":
						continue
					if (previous.get(field) or "") != (doc.get(field) or "") and (
						previous.get(field) or doc.get(field)
					):
						frappe.throw(
							_("Preference record ownership cannot be changed."),
							frappe.PermissionError,
						)
			return
		if doc.doctype not in FACILITY_MANAGEABLE_SHARED_DOCTYPES:
			frappe.throw(
				_("Platform setup records are managed by the CashBuk superadmin."),
				frappe.PermissionError,
			)
		if not _supported_companies(doc.doctype, allowed):
			frappe.throw(_("This module is disabled for your facility."), frappe.PermissionError)
		return

	if category == "system":
		if doc.doctype == "Company":
			if doc.is_new():
				frappe.throw(
					_("Only the CashBuk superadmin can create a facility."), frappe.PermissionError
				)
			if doc.name not in allowed:
				frappe.throw(_("You do not have access to this facility."), frappe.PermissionError)
			previous = doc.get_doc_before_save()
			if previous:
				protected = {
					"is_platform_facility",
					"company_name",
					"abbr",
					"parent_company",
					"is_group",
					"enable_user_limit",
					"max_users",
					"facility_admin_name",
					"facility_admin_email",
					"facility_admin_password",
				}
				for fieldname in protected:
					if previous.get(fieldname) != doc.get(fieldname):
						frappe.throw(
							_("Only the CashBuk superadmin can change {0} of a facility.").format(
								_(fieldname.replace("_", " ").title())
							),
							frappe.PermissionError,
						)
			_validate_links(doc, allowed)
			# Module changes are validated by Company.validate.
			return
		if doc.doctype == "User":
			validate_user_policy(doc, method)
			return
		if doc.doctype == "User Permission":
			validate_user_permission_policy(doc, method)
			return

	if category == "company":
		if not _supported_companies(doc.doctype, allowed):
			frappe.throw(_("This module is disabled for your facility."), frappe.PermissionError)
		if _child_scoped_setup_info(doc.doctype):
			_validate_child_scoped_setup_doc(doc, allowed, user)
			return
		if doc.is_new():
			company = doc.get("company") or get_default_company_for_user(user)
			if not company or company not in allowed:
				frappe.throw(
					_("Select one of your facility's records."), frappe.PermissionError
				)
			doc.set("company", company)
		else:
			previous = doc.get_doc_before_save()
			if previous and previous.get("company") != doc.get("company"):
				frappe.throw(
					_("The facility of a document cannot be changed after creation."),
					frappe.PermissionError,
				)
			if doc.get("company") not in allowed:
				frappe.throw(_("You do not have access to this facility."), frappe.PermissionError)
		company = doc.get("company")
		if company and not facility_supports_doctype(doc.doctype, company):
			frappe.throw(_("This module is disabled for your facility."), frappe.PermissionError)
		_validate_links(doc, allowed)

	elif category == "restricted":
		if not _supported_companies(doc.doctype, allowed):
			frappe.throw(_("This module is disabled for your facility."), frappe.PermissionError)
		_validate_facility_restricted_master(doc, allowed)
		if not _can_write_restricted_master(doc, allowed):
			frappe.throw(
				_("This master is shared between facilities and can only be changed by the CashBuk superadmin."),
				frappe.PermissionError,
			)
		_validate_links(doc, allowed)

	elif category in ("contact", "link", "reference"):
		if not _supported_companies(doc.doctype, allowed):
			frappe.throw(_("This module is disabled for your facility."), frappe.PermissionError)
		_validate_links(doc, allowed)
		# Ownership of contacts/reference rows is validated by their links.
		if category == "contact":
			links = _get_doc_link_pairs(doc)
			if links and not all(_is_doc_accessible(dt, name, allowed, 1) for dt, name in links):
				frappe.throw(
					_("You cannot link a contact to another facility."), frappe.PermissionError
				)
		elif category == "reference":
			refs = _get_reference_links(doc)
			if refs and not all(_is_doc_accessible(dt, name, allowed, 1) for dt, name in refs):
				frappe.throw(
					_("You cannot reference a document from another facility."),
					frappe.PermissionError,
				)
		elif category == "link":
			if not _can_access_link_doc(doc, allowed, 1):
				frappe.throw(
					_("This document belongs to another facility."), frappe.PermissionError
				)


def _validate_facility_restricted_master(doc, allowed: set[str]):
	"""Isolate facility-created masters by default and stop sharing changes."""
	previous = doc.get_doc_before_save()
	allowed_rows = doc.get("allowed_companies") or []
	current_companies = {row.get("company") for row in allowed_rows if row.get("company")}
	if doc.is_new():
		doc.set("restrict_to_companies", 1)
		if not current_companies:
			doc.set(
				"allowed_companies",
				[{"company": company} for company in sorted(allowed)],
			)
		elif not current_companies.issubset(allowed):
			frappe.throw(
				_("You can only restrict a master to your own facilities."), frappe.PermissionError
			)
		return
	if not previous:
		return
	prev_restricted = bool(previous.get("restrict_to_companies"))
	prev_companies = {
		row.get("company") for row in (previous.get("allowed_companies") or []) if row.get("company")
	}
	new_restricted = bool(doc.get("restrict_to_companies"))
	if not prev_restricted:
		# A shared (unrestricted) master is managed by the platform superadmin only.
		if new_restricted or current_companies != prev_companies:
			frappe.throw(
				_("Only the CashBuk superadmin can restrict or share a platform master."),
				frappe.PermissionError,
			)
		return
	if prev_restricted:
		if not new_restricted:
			frappe.throw(
				_("Only the CashBuk superadmin can share a master with other facilities."),
				frappe.PermissionError,
			)
		if current_companies != prev_companies:
			frappe.throw(
				_("Only the CashBuk superadmin can change which facilities share a master."),
				frappe.PermissionError,
			)
	return


def validate_user_policy(doc, method=None):
	if _should_skip_policy(doc):
		return
	from erpnext.healthbuk import is_cloud

	if is_platform_admin(frappe.session.user):
		# Keep the role implication for platform admins.
		roles = {row.role for row in (doc.get("roles") or []) if row.get("role")}
		if is_cloud():
			if (
				"System Manager" in roles
				and SUPERADMIN_ROLE not in roles
				and roles.intersection(FACILITY_ROLES)
			):
				frappe.throw(
					_("Facility users cannot be given the System Manager role in cloud mode."),
					frappe.PermissionError,
				)
			if (
				"System Manager" in roles
				and SUPERADMIN_ROLE not in roles
				and frappe.session.user != "Administrator"
			):
				frappe.throw(
					_("Grant the HealthBuk Superadmin role instead of System Manager."),
					frappe.PermissionError,
				)
		if SUPERADMIN_ROLE in roles and "System Manager" not in roles:
			doc.append("roles", {"role": "System Manager"})
		return
	actor = frappe.session.user
	if actor == doc.name:
		# Self-service profile edits: role changes are never allowed here.
		previous = doc.get_doc_before_save()
		if previous:
			old_roles = {row.role for row in (previous.get("roles") or []) if row.role}
			new_roles = {row.role for row in (doc.get("roles") or []) if row.role}
			if old_roles != new_roles:
				frappe.throw(
					_("You cannot change your own roles."), frappe.PermissionError
				)
		return
	if not is_facility_admin(actor):
		frappe.throw(_("You are not permitted to manage users."), frappe.PermissionError)
	allowed = get_allowed_companies(actor) or set()
	if doc.is_new():
		if not allowed:
			frappe.throw(_("You do not have access to any facility."), frappe.PermissionError)
	else:
		if doc.name in ("Administrator", "Guest") or is_platform_admin(doc.name):
			frappe.throw(
				_("You cannot manage a platform administrator."), frappe.PermissionError
			)
		target_companies = _get_user_company_permissions(doc.name)
		if not target_companies or not target_companies.issubset(allowed):
			frappe.throw(
				_("You can only manage users of your own facility."), frappe.PermissionError
			)
		previous = doc.get_doc_before_save()
		if previous:
			old_roles = {row.role for row in (previous.get("roles") or []) if row.role}
			if old_roles - FACILITY_ROLE_CEILING - FACILITY_ROLES:
				frappe.throw(
					_("You cannot change roles of a user with platform-level access."),
					frappe.PermissionError,
				)
	roles = {row.role for row in (doc.get("roles") or []) if row.get("role")}
	disallowed = roles - FACILITY_ROLE_CEILING - FACILITY_ROLES
	if disallowed or roles.intersection(FORBIDDEN_FACILITY_ROLES):
		frappe.throw(
			_("Facility admins cannot assign the role(s): {0}").format(
				", ".join(sorted(disallowed or roles.intersection(FORBIDDEN_FACILITY_ROLES)))
			),
			frappe.PermissionError,
		)
	if not roles.intersection(FACILITY_ROLES):
		doc.append("roles", {"role": FACILITY_USER_ROLE})
	target_companies = allowed if doc.is_new() else (_get_user_company_permissions(doc.name) or allowed)
	_enforce_facility_user_limit(doc, target_companies)
	if doc.is_new():
		doc.flags.healthbuk_assign_companies = sorted(allowed)


def after_insert_user_policy(doc, method=None):
	if doc.doctype != "User":
		return
	companies = doc.flags.get("healthbuk_assign_companies") or []
	if companies:
		from frappe.permissions import add_user_permission

		previous_skip = getattr(frappe.flags, "healthbuk_skip_policy", False)
		frappe.flags.healthbuk_skip_policy = True
		try:
			for company in companies:
				if not frappe.db.exists("Company", company):
					continue
				add_user_permission(
					"Company",
					company,
					doc.name,
					ignore_permissions=True,
				)
		finally:
			frappe.flags.healthbuk_skip_policy = previous_skip
	sync_user_facility_module_roles(doc.name)


def validate_user_permission_policy(doc, method=None):
	if _should_skip_policy(doc):
		return
	if is_platform_admin(frappe.session.user):
		return
	actor = frappe.session.user
	if not is_facility_admin(actor):
		if doc.get("user") != actor:
			frappe.throw(
				_("You are not permitted to manage User Permissions."), frappe.PermissionError
			)
	allowed = get_allowed_companies(actor) or set()
	if not allowed:
		frappe.throw(_("You do not have access to any facility."), frappe.PermissionError)
	target_user = doc.get("user")
	if target_user and target_user != actor:
		if not is_facility_admin(actor):
			frappe.throw(
				_("You can only manage your own User Permissions."), frappe.PermissionError
			)
		if is_platform_admin(target_user):
			frappe.throw(
				_("You cannot change platform administrator permissions."), frappe.PermissionError
			)
		target_companies = _get_user_company_permissions(target_user)
		if not target_companies or not target_companies.issubset(allowed):
			frappe.throw(
				_("You can only manage users of your own facility."), frappe.PermissionError
			)
	if doc.get("allow") == "Company":
		if doc.get("for_value") not in allowed:
			frappe.throw(
				_("You can only grant access to your own facility."), frappe.PermissionError
			)
	elif doc.get("allow") and doc.get("for_value"):
		if not _is_doc_accessible(doc.get("allow"), doc.get("for_value"), allowed, 0):
			frappe.throw(
				_("You cannot grant permission on a record from another facility."),
				frappe.PermissionError,
			)


# ---------------------------------------------------------------------------
# Session and request hooks
# ---------------------------------------------------------------------------


def after_setup_wizard(args=None):
	"""Finish platform role/module setup after the setup wizard creates the site owner."""
	from erpnext.healthbuk import is_cloud

	args = args or {}
	try:
		from erpnext.healthbuk_install import add_role, ensure_company_modules, ensure_roles

		previous_skip = getattr(frappe.flags, "healthbuk_skip_policy", False)
		previous_module_skip = getattr(frappe.flags, "healthbuk_skip_module_auth", False)
		frappe.flags.healthbuk_skip_policy = True
		frappe.flags.healthbuk_skip_module_auth = True
		try:
			ensure_roles()
			ensure_company_modules()
		finally:
			frappe.flags.healthbuk_skip_policy = previous_skip
			frappe.flags.healthbuk_skip_module_auth = previous_module_skip
	except Exception:
		frappe.log_error(title="CashBuk setup wizard post-processing failed")

	if not is_cloud():
		return

	try:
		from erpnext.healthbuk_install import add_role

		user = None
		email = (args.get("email") or "").strip().lower()
		if email:
			user = frappe.db.get_value("User", {"email": email}, "name")
		if not user:
			rows = frappe.get_all(
				"Has Role",
				filters={
					"role": "System Manager",
					"parenttype": "User",
					"parent": ("not in", ["Administrator", "Guest"]),
				},
				pluck="parent",
				order_by="creation asc",
				limit=1,
				ignore_permissions=True,
			)
			user = rows[0] if rows else None
		if user and user not in ("Administrator", "Guest"):
			add_role(user, SUPERADMIN_ROLE)
			add_role(user, "System Manager")
	except Exception:
		frappe.log_error(title="CashBuk could not assign the superadmin role after setup")
	clear_module_cache()
	frappe.clear_cache()


def on_session_creation():
	"""Ensure the first cloud operator account becomes the CashBuk superadmin."""
	user = frappe.session.user
	if not user or user in ("Guest", "Administrator"):
		return
	try:
		if not frappe.db.get_value("User", user, "enabled"):
			return
		roles = set(frappe.get_roles(user))
		if SUPERADMIN_ROLE in roles:
			if "System Manager" not in roles:
				_add_role_if_missing(user, "System Manager")
			return
		# First cloud user with System Manager (created by the setup wizard)
		# becomes the platform superadmin when no superadmin exists yet.
		if "System Manager" not in roles:
			return
		from erpnext.healthbuk import is_cloud

		if not is_cloud():
			return
		has_superadmin = frappe.db.sql(
			"select 1 from `tabHas Role` where role=%s and parent != 'Administrator' limit 1",
			(SUPERADMIN_ROLE,),
		)
		if not has_superadmin:
			_add_role_if_missing(user, SUPERADMIN_ROLE)
	except Exception:
		frappe.log_error(title="CashBuk could not assign superadmin role")


def _add_role_if_missing(user: str, role: str):
	if not frappe.db.exists("Role", role):
		return
	if frappe.db.exists("Has Role", {"parent": user, "role": role}):
		return
	doc = frappe.get_doc("User", user)
	doc.append("roles", {"role": role})
	doc.flags.ignore_permissions = True
	doc.flags.ignore_validate = True
	doc.save(ignore_permissions=True)


def _parse_json_maybe(value):
	if isinstance(value, str):
		try:
			return json.loads(value)
		except Exception:
			return None
	return value


def _form_doc_targets(form: dict) -> list[tuple[str, str | None]]:
	targets: list[tuple[str, str | None]] = []
	for key in ("doc", "document"):
		doc = _parse_json_maybe(form.get(key))
		if isinstance(doc, dict) and doc.get("doctype"):
			targets.append((doc.get("doctype"), doc.get("name") or doc.get("docname")))
	for key in ("docs", "items"):
		docs = _parse_json_maybe(form.get(key))
		if isinstance(docs, list):
			for item in docs:
				if isinstance(item, dict) and item.get("doctype"):
					targets.append((item.get("doctype"), item.get("name") or item.get("docname")))
	doctype = form.get("doctype") or form.get("document_type")
	if doctype:
		targets.append((doctype, form.get("name") or form.get("docname") or form.get("doc_name")))
	return targets


def _page_allowed_for_user(name: str, user: str) -> bool:
	if not name or name in PLATFORM_ONLY_PAGES:
		return False
	if not user or user == "Guest" or is_platform_admin(user):
		return True
	return facility_supports_item("page", name, modules=get_user_enabled_modules(user))


def _guard_doctype_request(ptype: str, doctype: str, name: str | None = None, name_is_meta: bool = False):
	if not doctype:
		return
	user = frappe.session.user
	if not user or user == "Guest" or is_platform_admin(user):
		return
	category = classify_doctype(doctype)
	if category is None:
		# Some generic UI methods carry a Report/Page name in a ``doctype``
		# argument (for example User Settings keys). Only installed DocTypes
		# need tenancy gating here.
		if not frappe.db.exists("DocType", doctype):
			return
		frappe.throw(
			_("This record type is not available to facility users."), frappe.PermissionError
		)
	if category == "child":
		if name_is_meta and ptype == "meta":
			return
		frappe.throw(_("Child tables are not accessible directly."), frappe.PermissionError)
	if category == "platform":
		frappe.throw(
			_("This system record is managed by the CashBuk superadmin."),
			frappe.PermissionError,
		)
	if doctype == "Page" and name and not _page_allowed_for_user(name, user):
		frappe.throw(
			_("You do not have access to this page."),
			frappe.PermissionError,
		)
	allowed = get_allowed_companies(user) or set()
	if not allowed:
		frappe.throw(_("You do not have access to any facility."), frappe.PermissionError)
	if category == "system":
		if doctype == "Company":
			if name and name not in allowed:
				frappe.throw(_("You do not have access to this facility."), frappe.PermissionError)
			if ptype in ("create", "delete"):
				frappe.throw(
					_("Only the CashBuk superadmin can create or delete a facility."),
					frappe.PermissionError,
				)
			return
		if doctype == "User":
			if name and not _user_can_manage_target_user(user, name, allowed):
				frappe.throw(_("You do not have access to this user."), frappe.PermissionError)
			return
	if not _supported_companies(doctype, allowed):
		frappe.throw(_("This module is disabled for your facility."), frappe.PermissionError)
	if category == "shared":
		if doctype in USER_OWNED_SHARED_DOCTYPES:
			if name and ptype != "create":
				if not frappe.db.exists(doctype, name):
					return
				doc = frappe.get_doc(doctype, name)
				if not _has_document_permission(doc, ptype, user):
					frappe.throw(
						_("You do not have access to this document."), frappe.PermissionError
					)
			return
		# Reads of shared setup are fine; write endpoints are refused here.
		if ptype in WRITE_PTYPES and doctype not in FACILITY_MANAGEABLE_SHARED_DOCTYPES:
			frappe.throw(
				_("Platform setup records are managed by the CashBuk superadmin."),
				frappe.PermissionError,
			)
		return
	if name and ptype != "create":
		# New documents arrive with a temporary ``new-...`` name before the
		# server assigns the real name. Check existence with db.exists so the
		# probe does not raise (and leave) a "not found" message in message_log.
		if not frappe.db.exists(doctype, name):
			return
		doc = frappe.get_doc(doctype, name)
		if not _has_document_permission(doc, ptype, user):
			frappe.throw(
				_("You do not have access to this document."), frappe.PermissionError
			)


RESOURCE_PTYPE_BY_METHOD = {
	"GET": "read",
	"POST": "create",
	"PUT": "write",
	"PATCH": "write",
	"DELETE": "delete",
	"QUERY": "read",
}

CLIENT_METHODS = {
	"frappe.client.get": "read",
	"frappe.client.get_value": "read",
	"frappe.client.get_count": "read",
	"frappe.client.get_list": "read",
	"frappe.client.list_documents": "read",
	"frappe.client.get_single_value": "read",
	"frappe.client.insert": "create",
	"frappe.client.insert_many": "create",
	"frappe.client.save": "write",
	"frappe.client.set_value": "write",
	"frappe.client.delete": "delete",
	"frappe.client.rename_doc": "write",
	"frappe.client.submit": "submit",
	"frappe.client.cancel": "cancel",
	"frappe.client.bulk_update": "write",
	"frappe.client.attach_file": "write",
	"frappe.client.has_permission": "read",
	"frappe.client.get_doc_permissions": "read",
	"frappe.client.is_document_amended": "read",
	"frappe.client.validate_link_and_fetch": "read",
	"frappe.desk.reportview.get": "read",
	"frappe.desk.reportview.get_count": "read",
	"frappe.desk.reportview.export_query": "export",
	"frappe.desk.reportview.delete_items": "delete",
	"frappe.desk.search.search_link": "read",
	"frappe.desk.query_report.run": "report",
	"frappe.desk.query_report.export_query": "export",
	"frappe.desk.form.load.getdoc": "read",
	"frappe.desk.form.load.getdoctype": "read",
	"frappe.desk.form.load.get_attachments": "read",
	"frappe.desk.form.save.savedocs": "write",
	"frappe.desk.form.utils.add_comment": "read",
	"frappe.share.add": "share",
	"frappe.share.remove": "share",
	"frappe.core.doctype.file.file.get_files": "read",
}


def _guard_report_request(ptype: str, method_path: str, user: str):
	if not user or user == "Guest" or is_platform_admin(user):
		return
	form = getattr(frappe.local, "form_dict", None) or {}
	report_name = form.get("report_name")
	if not report_name:
		return
	report = frappe.db.get_value(
		"Report", report_name, ["ref_doctype", "module", "name"], as_dict=True
	)
	if not report:
		return
	enabled_modules = get_user_enabled_modules(user)
	if not _module_item_allowed("report", report.name, enabled_modules, report.module):
		frappe.throw(_("This module is disabled for your facility."), frappe.PermissionError)
	if not facility_supports_item("report", report.name, modules=enabled_modules):
		frappe.throw(_("This module is disabled for your facility."), frappe.PermissionError)
	if report.ref_doctype:
		_guard_doctype_request(ptype, report.ref_doctype)


def _guard_form_targets(ptype: str, form: dict, user: str):
	targets = _form_doc_targets(form)
	for doctype, name in targets:
		_guard_doctype_request(ptype, doctype, name)
	return bool(targets)


def _guard_client_method(method_path: str, user: str, http_method: str = "GET"):
	form = getattr(frappe.local, "form_dict", None) or {}
	if not isinstance(form, dict):
		form = {}
	method_path = method_path.rstrip("/")

	if method_path in (
		"frappe.model.utils.user_settings.get",
		"frappe.model.utils.user_settings.save",
	):
		# The ``doctype`` argument is a User Settings key and may be a Report
		# name (for example "General Ledger"), not a model DocType.
		return

	if method_path in ("run_doc_method", "frappe.handler.run_doc_method"):
		dt = form.get("dt") or form.get("doctype")
		dn = form.get("dn") or form.get("docname") or form.get("name")
		ptype = "read" if http_method == "GET" else "write"
		if dt:
			_guard_doctype_request(ptype, dt, dn)
		return

	if method_path in ("getpage", "frappe.desk.desk_page.getpage"):
		page_name = form.get("name") or form.get("page_name")
		if page_name and not _page_allowed_for_user(page_name, user):
			frappe.throw(
				_("You do not have access to this page."),
				frappe.PermissionError,
			)
		return

	if method_path in ("upload_file", "frappe.core.doctype.file.file.upload_file"):
		doctype = form.get("attached_to_doctype") or form.get("doctype")
		name = form.get("attached_to_name") or form.get("docname") or form.get("name")
		if doctype:
			_guard_doctype_request("write", doctype, name)
		return

	if method_path in (
		"bulk_delete",
		"bulk_update",
		"frappe.api.v2.bulk_delete",
		"frappe.api.v2.bulk_update",
		"frappe.client.bulk_update",
	):
		if method_path == "frappe.client.bulk_update":
			_guard_form_targets("write", form, user)
			return
		if method_path in ("bulk_delete", "frappe.api.v2.bulk_delete"):
			_guard_form_targets("delete", form, user)
			return
		_guard_form_targets("write", form, user)
		return

	ptype = CLIENT_METHODS.get(method_path)
	if ptype:
		if method_path in (
			"frappe.desk.query_report.run",
			"frappe.desk.query_report.export_query",
		):
			_guard_report_request(ptype, method_path, user)
			return
		if method_path in (
			"frappe.client.insert",
			"frappe.client.insert_many",
			"frappe.client.save",
			"frappe.client.submit",
			"frappe.client.bulk_update",
			"frappe.desk.form.save.savedocs",
		):
			_guard_form_targets(ptype, form, user)
			return
		if method_path in ("frappe.share.add", "frappe.share.remove"):
			doctype = form.get("doctype")
			name = form.get("name")
			if doctype:
				_guard_doctype_request("share", doctype, name)
			return
		if method_path in (
			"frappe.desk.form.load.getdoctype",
		):
			doctype = form.get("doctype")
			if doctype:
				_guard_doctype_request("read", doctype)
			return
		if method_path == "frappe.client.has_permission":
			doctype = form.get("doctype")
			if doctype:
				_guard_doctype_request(
					(form.get("perm_type") or "read"), doctype, form.get("docname")
				)
			return
		if method_path == "frappe.client.validate_link_and_fetch":
			doctype = form.get("doctype")
			if doctype:
				_guard_doctype_request("read", doctype, form.get("docname"))
			return
		if method_path == "frappe.client.rename_doc":
			doctype = form.get("doctype")
			if doctype:
				_guard_doctype_request("write", doctype, form.get("old_name"))
			return
		if method_path == "frappe.core.doctype.file.file.get_files":
			doctype = form.get("attached_to_doctype") or form.get("doctype")
			name = form.get("attached_to_name") or form.get("docname") or form.get("name")
			if doctype:
				_guard_doctype_request("read", doctype, name)
			return
		if method_path == "frappe.client.attach_file":
			doctype = form.get("doctype")
			if doctype:
				_guard_doctype_request("write", doctype, form.get("docname"))
			return
		if method_path in (
			"frappe.client.cancel",
			"frappe.client.submit",
			"frappe.client.set_value",
			"frappe.client.delete",
			"frappe.desk.reportview.delete_items",
		):
			doctype = form.get("doctype")
			if doctype:
				_guard_doctype_request(
					ptype, doctype, form.get("name") or form.get("docname")
				)
			return
		doctype = form.get("doctype") or form.get("document_type")
		name = form.get("name") or form.get("docname")
		if doctype:
			_guard_doctype_request(ptype, doctype, name)
		elif form.get("attached_to_doctype"):
			_guard_doctype_request(
				"read", form.get("attached_to_doctype"), form.get("attached_to_name")
			)
		return

	# /api/v2/method/<doctype>/<method> or arbitrary whitelisted method.
	if "/" in method_path:
		first = method_path.split("/", 1)[0]
		if frappe.db.exists("DocType", first):
			ptype = "read" if http_method in ("GET", "QUERY") else "write"
			_guard_doctype_request(
				ptype,
				first,
				form.get("name") or form.get("docname") or form.get("dn"),
			)
			return
	if not _guard_form_targets("read", form, user):
		# Methods without a target document still must respect module gating
		# when they carry a report name.
		_guard_report_request("report", method_path, user)


def before_request():
	request = getattr(frappe.local, "request", None)
	if not request:
		return
	user = getattr(frappe.session, "user", None)
	if not user or user == "Guest" or is_platform_admin(user):
		return
	raw_path = (request.path or "").rstrip("/")
	if not raw_path.startswith("/api/"):
		return
	rel = raw_path[len("/api/") :]
	for version in ("v1/", "v2/"):
		if rel.startswith(version):
			rel = rel[len(version) :]
			break
	method = (request.method or "GET").upper()

	if rel.startswith("method/"):
		_guard_client_method(unquote(rel[len("method/") :]).rstrip("/"), user, method)
		return

	if rel.startswith("resource/"):
		parts = [unquote(part) for part in rel[len("resource/") :].split("/") if part]
		if not parts:
			return
		doctype = parts[0]
		name = parts[1] if len(parts) > 1 else None
		ptype = RESOURCE_PTYPE_BY_METHOD.get(method, "read")
		if method == "POST" and len(parts) > 1:
			# POST on a resource name invokes a document method.
			ptype = "read"
		_guard_doctype_request(ptype, doctype, name)
		return

	if rel.startswith("document/"):
		parts = [unquote(part) for part in rel[len("document/") :].split("/") if part]
		if not parts:
			return
		doctype = parts[0]
		if len(parts) == 1:
			_guard_doctype_request(
				"read" if method in ("GET", "QUERY") else "create", doctype
			)
			return
		if parts[1] in ("bulk_delete", "bulk_update"):
			ptype = "delete" if parts[1] == "bulk_delete" else "write"
			_guard_doctype_request(ptype, doctype)
			_guard_form_targets(ptype, getattr(frappe.local, "form_dict", None) or {}, user)
			return
		name = parts[1]
		if len(parts) > 2 and parts[2] == "method":
			ptype = "write" if method in ("POST", "PUT", "PATCH") else "read"
			_guard_doctype_request(ptype, doctype, name)
			return
		if len(parts) > 2 and parts[2] == "copy":
			_guard_doctype_request("read", doctype, name)
			return
		ptype = RESOURCE_PTYPE_BY_METHOD.get(method, "read")
		_guard_doctype_request(ptype, doctype, name)
		return

	if rel.startswith("doctype/"):
		parts = [unquote(part) for part in rel[len("doctype/") :].split("/") if part]
		if parts:
			if len(parts) > 1 and parts[1] == "meta":
				_guard_doctype_request("meta", parts[0], name_is_meta=True)
			else:
				_guard_doctype_request("read", parts[0])
		return


# ---------------------------------------------------------------------------
# Boot filtering
# ---------------------------------------------------------------------------


def _desk_route_slug(value: str | None) -> str:
	return (value or "").strip().lower().replace(" ", "-")


def _desk_shell_slug(value: str | None) -> str:
	return re.sub(r"\s+", "-", (value or "").lower().replace("&", " and ").strip())


def _in_desk_shell(path: str, shell: str | None) -> str:
	if not shell or not path or not path.startswith("/desk/"):
		return path
	rest = path[len("/desk/") :]
	match = re.search(r"[?#]", rest)
	if match:
		route, suffix = rest[: match.start()], rest[match.start() :]
	else:
		route, suffix = rest, ""
	slug = _desk_shell_slug(shell)
	if route == slug or route.startswith(slug + "/"):
		return path
	return f"/desk/{slug}/{route}{suffix}"


def _desk_workspace_route(name: str, shell: str, bootinfo: dict) -> str:
	pages = {
		page.get("name"): page
		for page in ((bootinfo.get("workspaces") or {}).get("pages") or [])
		if isinstance(page, dict) and page.get("name")
	}
	page = pages.get(name)
	title = (page or {}).get("title") or name
	public = True if page is None else bool(page.get("public", 1))
	path = f"/desk/{_desk_route_slug(name)}"
	if not public:
		path = f"/desk/private/{_desk_route_slug(title)}"
	return _in_desk_shell(path, shell)


def _desk_sidebar_item_route(item: dict, shell: str, bootinfo: dict) -> str | None:
	if item.get("type") not in (None, "Link"):
		return None
	link_type = item.get("link_type")
	link_to = item.get("link_to")
	if link_type == "Workspace" and link_to:
		return _desk_workspace_route(link_to, shell, bootinfo)
	if link_type == "DocType" and link_to:
		return _in_desk_shell(f"/desk/{_desk_route_slug(link_to)}", shell)
	if link_type == "Page" and link_to:
		return _in_desk_shell(f"/desk/{_desk_route_slug(link_to)}", shell)
	if link_type == "Dashboard" and link_to:
		return _in_desk_shell(f"/desk/dashboard-view/{_desk_route_slug(link_to)}", shell)
	if link_type == "URL":
		return item.get("url") or None
	return None


def _resolve_dashboard_route(bootinfo: dict) -> str | None:
	sidebars = bootinfo.get("module_sidebars")
	if not isinstance(sidebars, dict) or not sidebars:
		return None
	home_shell = bootinfo.get("home_shell")
	if home_shell not in sidebars:
		home_shell = next(iter(sidebars), None)
	if not home_shell:
		return None

	default_workspace = ((bootinfo.get("user") or {}).get("default_workspace") or {}).get("name")
	if default_workspace:
		shell = None
		if default_workspace in ((sidebars.get(home_shell) or {}).get("workspaces") or []):
			shell = home_shell
		else:
			for name, entry in sidebars.items():
				if isinstance(entry, dict) and default_workspace in (entry.get("workspaces") or []):
					shell = name
					break
		if shell:
			return _desk_workspace_route(default_workspace, shell, bootinfo)

	for item in (sidebars.get(home_shell) or {}).get("items") or []:
		if not isinstance(item, dict):
			continue
		route = _desk_sidebar_item_route(item, home_shell, bootinfo)
		if route:
			return route

	for workspace in (sidebars.get(home_shell) or {}).get("workspaces") or []:
		if workspace:
			return _desk_workspace_route(workspace, home_shell, bootinfo)
	return None


def _filter_bootinfo(bootinfo=None, **kwargs):
	bootinfo = bootinfo or kwargs.get("bootinfo")
	if not bootinfo or not isinstance(bootinfo, dict):
		return
	user = getattr(frappe.session, "user", None)
	try:
		bootinfo["healthbuk_can_manage_modules"] = can_manage_facility_modules(user)
	except Exception:
		bootinfo["healthbuk_can_manage_modules"] = False
	is_facility_user = bool(user and user != "Guest" and not is_platform_admin(user))
	bootinfo["healthbuk_is_facility_user"] = is_facility_user
	bootinfo["healthbuk_dashboard_route"] = None
	if not user or user == "Guest":
		return
	if is_platform_admin(user):
		companies = frappe.get_all("Company", pluck="name", ignore_permissions=True)
		default_company = frappe.defaults.get_user_default("Company", user=user)
		if not default_company or default_company not in companies:
			default_company = (
				frappe.db.get_value("Company", {"is_platform_facility": 1}, "name")
				or (companies[0] if companies else None)
			)
		if default_company:
			user_info = bootinfo.get("user")
			if isinstance(user_info, dict):
				defaults = user_info.setdefault("defaults", {})
				if isinstance(defaults, dict) and not defaults.get("company"):
					defaults["company"] = default_company
			sysdefaults = bootinfo.get("sysdefaults")
			if isinstance(sysdefaults, dict):
				if not sysdefaults.get("company"):
					sysdefaults["company"] = default_company
				if "default_company" in sysdefaults and not sysdefaults.get("default_company"):
					sysdefaults["default_company"] = default_company
		return
	allowed = get_allowed_companies(user) or set()
	enabled_modules = get_user_enabled_modules(user)
	disabled_selectable = set(SELECTABLE_MODULES) - enabled_modules
	try:
		from erpnext.healthbuk_modules import get_facility_modules

		if not allowed:
			disabled_selectable = set(SELECTABLE_MODULES)
	except Exception:
		pass

	# Hide disallowed and operator facilities from boot docs/defaults.
	docs = bootinfo.get("docs")
	if isinstance(docs, list):
		filtered_docs = []
		for doc in docs:
			doctype = doc.get("doctype")
			if doctype in (":Company", "Company") and doc.get("name") not in allowed:
				continue
			filtered_docs.append(doc)
		bootinfo["docs"] = filtered_docs

	sysdefaults = bootinfo.get("sysdefaults")
	if isinstance(sysdefaults, dict):
		default_company = sysdefaults.get("company") or sysdefaults.get("default_company")
		if default_company and default_company not in allowed:
			new_default = get_default_company_for_user(user)
			if new_default:
				sysdefaults["company"] = new_default
				if "default_company" in sysdefaults:
					sysdefaults["default_company"] = new_default
	# User defaults may still point at an inaccessible facility.
	user_info = bootinfo.get("user")
	if isinstance(user_info, dict):
		defaults = user_info.get("defaults")
		if isinstance(defaults, dict):
			company = defaults.get("company")
			if company and company not in allowed:
				new_default = get_default_company_for_user(user)
				if new_default:
					defaults["company"] = new_default
			user_blocks = defaults.get("block_modules")
			# keep existing user blocks, module gating is done below

	# Facility menu policy: non-platform users only see enabled business modules
	# plus filtered Setup/Users/Printing menus for Facility Admin.
	sidebars = bootinfo.get("module_sidebars")
	if isinstance(sidebars, dict):
		for shell in list(sidebars.keys()):
			entry = sidebars.get(shell) or {}
			if not isinstance(entry, dict):
				sidebars.pop(shell, None)
				continue
			if not _sidebar_shell_allowed(user, shell, entry, enabled_modules):
				sidebars.pop(shell, None)
				continue
			items = entry.get("items")
			if isinstance(items, list):
				filtered_items = [
					item
					for item in items
					if _sidebar_item_allowed(
						user, shell, item, enabled_modules, allowed
					)
				]
				filtered_items = _prune_sidebar_sections(filtered_items)
				if not filtered_items:
					sidebars.pop(shell, None)
					continue
				entry["items"] = filtered_items

	entity_module = bootinfo.get("entity_module")
	if isinstance(entity_module, dict):
		for key in list(entity_module.keys()):
			shell = entity_module.get(key)
			if isinstance(shell, dict):
				shell = shell.get("sidebar") or shell.get("name")
			if shell and shell not in (sidebars or {}):
				entity_module.pop(key, None)
				continue
			if frappe.db.exists("DocType", key) and not _menu_doctype_allowed(
				key, user, enabled_modules, allowed, shell=None
			):
				entity_module.pop(key, None)

	dock = bootinfo.get("dock")
	if isinstance(dock, dict):
		for app_name, entries in list(dock.items()):
			if not isinstance(entries, list):
				continue
			new_entries = []
			for entry in entries:
				if not isinstance(entry, dict):
					continue
				link_to = entry.get("link_to")
				link_type = entry.get("link_type")
				if link_type == "Sidebar" and link_to and link_to not in (sidebars or {}):
					continue
				if link_type == "Workspace" and link_to and not _boot_workspace_allowed(
					link_to, enabled_modules, allowed=allowed, user=user
				):
					continue
				new_entries.append(entry)
			dock[app_name] = new_entries

	app_data = bootinfo.get("app_data")
	if isinstance(app_data, list):
		for app in app_data:
			if not isinstance(app, dict):
				continue
			dock_entries = app.get("dock")
			if isinstance(dock_entries, list):
				new_entries = []
				for entry in dock_entries:
					if not isinstance(entry, dict):
						continue
					link_to = entry.get("link_to")
					link_type = entry.get("link_type")
					if link_type == "Sidebar" and link_to and link_to not in (sidebars or {}):
						continue
					if link_type == "Workspace" and link_to and not _boot_workspace_allowed(
						link_to, enabled_modules, allowed=allowed, user=user
					):
						continue
					new_entries.append(entry)
				app["dock"] = new_entries
			module_icons = app.get("module_icons")
			if isinstance(module_icons, list):
				hidden_slugs = {
					m.lower().replace(" ", "-") for m in (set(SELECTABLE_MODULES) - enabled_modules)
				} | {
					m.lower().replace(" ", "-") for m in NON_SELECTABLE_BUSINESS_MODULES
				} | {"printing", "setup", "system", "users"}
				app["module_icons"] = [
					icon
					for icon in module_icons
					if not isinstance(icon, dict)
					or not icon.get("route")
					or not icon.get("route").startswith("/desk/")
					or icon.get("route", "").split("/desk/")[-1].split("/")[0].lower()
					not in hidden_slugs
				]

	# Workspaces, reports, pages and dashboards.
	workspaces = bootinfo.get("workspaces")
	if isinstance(workspaces, dict):
		for key in ("pages", "private_pages"):
			pages = workspaces.get(key)
			if isinstance(pages, list):
				filtered_pages = []
				for page in pages:
					if not isinstance(page, dict) or not _workspace_page_allowed(
						user, page, enabled_modules, allowed
					):
						continue
					content = page.get("content")
					if content:
						is_string = isinstance(content, str)
						try:
							blocks = json.loads(content) if is_string else content
							if isinstance(blocks, list):
								blocks = _filter_workspace_blocks(
									blocks, user, enabled_modules, allowed
								)
								page["content"] = (
									json.dumps(blocks) if is_string else blocks
								)
						except Exception:
							pass
					filtered_pages.append(page)
				workspaces[key] = filtered_pages
		if isinstance(user_info, dict) and not is_facility_admin(user):
			business_workspaces = [
				page.get("name")
				for page in workspaces.get("pages") or []
				if isinstance(page, dict)
				and page.get("module") in SELECTABLE_MODULE_SET
				and page.get("module") != "Integrations"
			]
			if business_workspaces:
				user_info["default_workspace"] = {"name": business_workspaces[0]}

	allowed_reports = bootinfo.get("allowed_reports")
	if isinstance(allowed_reports, dict) and allowed_reports:
		report_names = list(allowed_reports.keys())
		meta_rows = frappe.get_all(
			"Report",
			filters={"name": ("in", report_names)},
			fields=["name", "module", "ref_doctype"],
			ignore_permissions=True,
		)
		report_meta = {row.name: row for row in meta_rows}
		for name in list(allowed_reports.keys()):
			row = report_meta.get(name)
			if not row:
				continue
			if not _report_allowed(name, enabled_modules, row.module):
				allowed_reports.pop(name, None)
				continue
			if row.ref_doctype and (
				classify_doctype(row.ref_doctype) == "platform"
				or not _supported_companies(row.ref_doctype, allowed)
			):
				allowed_reports.pop(name, None)

	pages = bootinfo.get("page_info")
	if isinstance(pages, dict) and pages:
		for name in list(pages.keys()):
			if name in PLATFORM_ONLY_PAGES or not _module_item_allowed(
				"page", name, enabled_modules
			):
				pages.pop(name, None)

	dashboards = bootinfo.get("dashboards")
	if isinstance(dashboards, list):
		bootinfo["dashboards"] = [
			d
			for d in dashboards
			if not isinstance(d, dict)
			or not d.get("module")
			or (
				_module_item_allowed(
					"dashboard", d.get("name"), enabled_modules, d.get("module")
				)
				and d.get("module") in SELECTABLE_MODULE_SET
				and d.get("module") in enabled_modules
			)
		]

	module_app = bootinfo.get("module_app")
	if isinstance(module_app, dict):
		for module in list(module_app.keys()):
			if module in NON_SELECTABLE_BUSINESS_MODULES:
				module_app.pop(module, None)
			elif module in SELECTABLE_MODULE_SET and module not in enabled_modules:
				module_app.pop(module, None)

	# Keep landing shells pointing at an existing shell. Non-superadmins land on Home.
	home_shell = bootinfo.get("home_shell")
	if isinstance(sidebars, dict):
		if not is_platform_admin(user) and "Home" in sidebars:
			bootinfo["home_shell"] = "Home"
			home_shell = "Home"
		if home_shell and home_shell not in sidebars:
			bootinfo["home_shell"] = next(iter(sidebars), "Home")
	canonical = bootinfo.get("canonical_shell")
	if isinstance(canonical, dict) and isinstance(sidebars, dict):
		for kind, mapping in list(canonical.items()):
			if not isinstance(mapping, dict):
				continue
			for key in list(mapping.keys()):
				if mapping.get(key) not in sidebars:
					mapping.pop(key, None)
	if is_facility_user:
		bootinfo["healthbuk_dashboard_route"] = _resolve_dashboard_route(bootinfo)


def get_doctype_module_safe(doctype: str) -> str | None:
	try:
		return frappe.get_meta(doctype).module
	except Exception:
		return None


FACILITY_ADMIN_SIDEBAR_ALLOW = {
	"Setup": frozenset(
		{
			"Company",
			"User",
			"User Permission",
			"Branch",
			"Department",
			"Designation",
			"Holiday List",
			"Authorization Rule",
			"Email Digest",
			"Email Template",
			"Letter Head",
			"Print Format",
			"Print Heading",
			"Transaction Deletion Record",
			"Call Log",
		}
	),
	"Users": frozenset({"User", "User Permission"}),
	"Printing": frozenset({"Print Format", "Print Heading", "Letter Head"}),
}
FACILITY_ADMIN_ALLOWED_SHELLS = frozenset(FACILITY_ADMIN_SIDEBAR_ALLOW)


def _is_section_break(item) -> bool:
	return isinstance(item, dict) and (
		item.get("type") == "Section Break"
		or item.get("link_type") == "Section Break"
	)


def _prune_sidebar_sections(items):
	result = []
	pending_section = None
	for item in items or []:
		if _is_section_break(item):
			pending_section = item
			continue
		if pending_section is not None:
			result.append(pending_section)
			pending_section = None
		result.append(item)
	return result


def _sidebar_shell_allowed(user, shell: str, entry: dict, enabled_modules: set[str]) -> bool:
	module = entry.get("module")
	if not module:
		try:
			module = frappe.db.get_value("Sidebar", shell, "module")
		except Exception:
			module = None
	if module in SELECTABLE_MODULE_SET:
		return module in enabled_modules
	if module in NON_SELECTABLE_BUSINESS_MODULES:
		return False
	if shell in FACILITY_ADMIN_ALLOWED_SHELLS:
		return is_facility_admin(user)
	return False


def _sidebar_item_allowed(
	user, shell: str, item, enabled_modules: set[str], allowed: set[str]
) -> bool:
	if not isinstance(item, dict):
		return True
	if _is_section_break(item):
		return True
	link_to = item.get("link_to")
	explicit_allow = False
	if shell in FACILITY_ADMIN_ALLOWED_SHELLS:
		if not is_facility_admin(user):
			return False
		if not link_to or link_to not in FACILITY_ADMIN_SIDEBAR_ALLOW[shell]:
			return False
		explicit_allow = True
	return _boot_item_allowed(
		item,
		enabled_modules,
		allowed,
		user=user,
		shell=shell,
		allow_optional=explicit_allow,
	)


def _menu_doctype_allowed(
	doctype: str,
	user,
	enabled_modules: set[str],
	allowed: set[str],
	shell: str | None = None,
	allow_optional: bool = False,
) -> bool:
	if not doctype or not frappe.db.exists("DocType", doctype):
		return False
	category = classify_doctype(doctype)
	if category in (None, "child", "platform"):
		return False
	# Platform-only Setup records stay out of facility menus (D5).
	if doctype in PLATFORM_ONLY_SETUP_DOCTYPES:
		return False
	if category == "template" and not allow_optional:
		return False
	if category == "shared" and not allow_optional and shell in FACILITY_ADMIN_ALLOWED_SHELLS:
		# The explicit Setup/Users/Printing allow-list already filtered items.
		return False
	if not _supported_companies(doctype, allowed):
		return False
	try:
		if not frappe.has_permission(doctype, "read", user=user):
			return False
	except Exception:
		return False
	return True


def _boot_item_allowed(
	item,
	enabled_modules: set[str],
	allowed: set[str] | None = None,
	user=None,
	shell: str | None = None,
	allow_optional: bool = False,
) -> bool:
	if not isinstance(item, dict):
		return True
	if _is_section_break(item):
		return True
	link_type = item.get("link_type")
	link_to = item.get("link_to")
	if not link_to:
		return True
	if allowed is None:
		allowed = get_allowed_companies(user) or set()
	if user is None:
		user = frappe.session.user
	if link_type == "DocType":
		return _menu_doctype_allowed(
			link_to,
			user,
			enabled_modules,
			allowed,
			shell=shell,
			allow_optional=allow_optional,
		)
	if link_type == "Report":
		row = frappe.db.get_value(
			"Report", link_to, ["module", "ref_doctype"], as_dict=True
		)
		if row:
			if not _report_allowed(link_to, enabled_modules, row.module):
				return False
			if row.ref_doctype and not _menu_doctype_allowed(
				row.ref_doctype, user, enabled_modules, allowed
			):
				return False
		return True
	if link_type == "Page":
		return link_to not in PLATFORM_ONLY_PAGES and _module_item_allowed(
			"page", link_to, enabled_modules
		)
	if link_type == "Workspace":
		return _boot_workspace_allowed(
			link_to, enabled_modules, allowed=allowed, user=user
		)
	return True


def _boot_workspace_allowed(
	workspace_name: str,
	enabled_modules: set[str],
	allowed: set[str] | None = None,
	user=None,
) -> bool:
	try:
		module = frappe.db.get_value("Workspace", workspace_name, "module")
	except Exception:
		module = None
	owners = get_owning_modules("workspace", workspace_name)
	if module:
		owners.add(module)
	if any(owner in SELECTABLE_MODULE_SET for owner in owners):
		return bool(owners.intersection(enabled_modules))
	if any(owner in NON_SELECTABLE_BUSINESS_MODULES for owner in owners):
		return False
	return base_module_item_allowed("workspace", workspace_name)


def _workspace_page_allowed(user, page: dict, enabled_modules: set[str], allowed: set[str]) -> bool:
	module = page.get("module")
	name = page.get("name")
	owners = get_owning_modules("workspace", name)
	if module:
		owners.add(module)
	if any(owner in SELECTABLE_MODULE_SET for owner in owners):
		return bool(owners.intersection(enabled_modules)) and _boot_item_allowed(
			page, enabled_modules, allowed, user=user
		)
	if any(owner in NON_SELECTABLE_BUSINESS_MODULES for owner in owners):
		return False
	return base_module_item_allowed("workspace", name)


def _workspace_module_enabled(module: str | None, enabled_modules: set[str]) -> bool:
	if not module or module not in SELECTABLE_MODULE_SET:
		return False
	return module in enabled_modules


def _filter_workspace_blocks(blocks, user, enabled_modules: set[str], allowed: set[str]):
	result = []
	for block in blocks or []:
		if not isinstance(block, dict):
			continue
		btype = block.get("type")
		data = block.get("data") or {}
		if btype == "onboarding":
			continue
		if btype == "number_card":
			name = data.get("number_card_name")
			row = (
				frappe.db.get_value(
					"Number Card", name, ["module", "document_type"], as_dict=True
				)
				if name
				else None
			)
			if not row or not _workspace_module_enabled(row.module, enabled_modules):
				continue
			if row.document_type and not _menu_doctype_allowed(
				row.document_type, user, enabled_modules, allowed
			):
				continue
		elif btype == "chart":
			name = data.get("chart_name")
			row = (
				frappe.db.get_value(
					"Dashboard Chart", name, ["module", "document_type"], as_dict=True
				)
				if name
				else None
			)
			if not row or not _workspace_module_enabled(row.module, enabled_modules):
				continue
			if row.document_type and not _menu_doctype_allowed(
				row.document_type, user, enabled_modules, allowed
			):
				continue
		elif btype == "shortcut":
			name = data.get("shortcut_name")
			row = (
				frappe.db.get_value(
					"Workspace Shortcut",
					{"name": name},
					["type", "link_to", "report_ref_doctype"],
					as_dict=True,
				)
				if name
				else None
			)
			if row is None and name:
				row = frappe.db.get_value(
					"Workspace Shortcut",
					{"label": name},
					["type", "link_to", "report_ref_doctype"],
					as_dict=True,
				)
			if not row:
				continue
			if row.type == "DocType" and not _menu_doctype_allowed(
				row.link_to, user, enabled_modules, allowed
			):
				continue
			if row.type == "Report" and not _report_allowed(
				row.link_to, enabled_modules
			):
				continue
			if row.type == "Report" and row.report_ref_doctype and not _menu_doctype_allowed(
				row.report_ref_doctype, user, enabled_modules, allowed
			):
				continue
			if row.type == "URL":
				continue
		elif btype == "quick_list":
			name = data.get("quick_list_name")
			row = (
				frappe.db.get_value(
					"Workspace Quick List",
					{"name": name},
					["document_type"],
					as_dict=True,
				)
				if name
				else None
			)
			if row is None and name:
				row = frappe.db.get_value(
					"Workspace Quick List",
					{"label": name},
					["document_type"],
					as_dict=True,
				)
			if not row or not _menu_doctype_allowed(
				row.document_type, user, enabled_modules, allowed
			):
				continue
		result.append(block)
	return result


def extend_bootinfo(bootinfo=None, **kwargs):
	_filter_bootinfo(bootinfo=bootinfo, **kwargs)


# ---------------------------------------------------------------------------
# Misc public helpers used by UI/server
# ---------------------------------------------------------------------------


def clear_company_caches(doc=None, method=None):
	clear_module_cache()
	try:
		frappe.cache.delete_key("bootinfo")
	except Exception:
		pass


def clear_user_caches(doc=None, method=None):
	try:
		if doc and doc.name:
			frappe.cache.hdel("bootinfo", doc.name)
	except Exception:
		pass


def get_facility_modules_for_user(user: str | None = None) -> dict[str, list[str]]:
	if not user:
		user = frappe.session.user
	allowed = get_allowed_companies(user)
	if allowed is None:
		allowed = set(frappe.get_all("Company", pluck="name", ignore_permissions=True))
	return {company: sorted(get_facility_modules(company)) for company in sorted(allowed)}


def can_manage_modules(user: str | None = None) -> bool:
	return can_manage_facility_modules(user)


def get_editable_modules_meta():
	return {
		"selectable_modules": list(SELECTABLE_MODULES),
		"default_modules": list(DEFAULT_FACILITY_MODULES),
		"can_manage": can_manage_modules(),
	}


def filter_companies_for_user(companies, user: str | None = None):
	allowed = get_allowed_companies(user)
	if allowed is None:
		return list(companies)
	return [company for company in companies if company in allowed]
