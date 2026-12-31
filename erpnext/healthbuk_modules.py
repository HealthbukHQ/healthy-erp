# Copyright (c) 2026, Frappe Technologies Pvt. Ltd. and contributors
# For license information, please see license.txt

"""CashBuk facility module entitlements.

The platform superadmin chooses which ERPNext modules a Facility (Company)
may use.  ``Accounts`` is offered by default but can be removed.  Everything
outside ``SELECTABLE_MODULES`` is base infrastructure and is always present.

D1 module rule: a module-owned item is available when at least one enabled
module owns it or brings the user to it, and shared masters that other modules
need (Customer, Supplier, Item, taxes, payment terms, ...) remain reachable even
when the module that owns them is switched off.  The tenancy layer in
:mod:`erpnext.healthbuk_tenancy` turns these answers into SQL query criteria,
document permission checks, request guards and menu/boot filtering.
"""

from __future__ import annotations

import frappe

from erpnext.healthbuk import is_self_hosted

SELECTABLE_MODULES = (
	"Accounts",
	"Buying",
	"Selling",
	"Stock",
	"Manufacturing",
	"Projects",
	"Assets",
	"Quality Management",
)

SELECTABLE_MODULE_SET = frozenset(SELECTABLE_MODULES)
DEFAULT_FACILITY_MODULES = ("Accounts",)

# Modules that are no longer offered by the facility picker and whose
# business DocTypes are blocked for every facility.  They can be reopened
# later by changing this set and the picker.
NON_SELECTABLE_BUSINESS_MODULES = frozenset(
	{
		"CRM",
		"EDI",
		"ERPNext Integrations",
		"Integrations",
		"Maintenance",
		"Subcontracting",
		"Support",
		"Telephony",
	}
)

# Base-module items have no selectable module owner.  Facilities get these by
# default (core ERPNext UI such as report-print); only platform/system-only
# items are explicitly blocked.
PLATFORM_ONLY_PAGES = frozenset(
	{
		"backups",
		"permission-manager",
		"print-designer-migration",
		"print-format-builder",
		"setup-wizard",
		"workflow-builder",
		"workspace-restore",
	}
)
BASE_MODULE_BLOCKED_PAGES = PLATFORM_ONLY_PAGES
BASE_MODULE_BLOCKED_REPORTS = frozenset(
	{
		"Audit System Hooks",
		"Database Storage Usage By Tables",
		"Document Share Report",
		"Permitted Documents For User",
		"Prepared Report Analytics",
		"User Doctype Permissions",
	}
)
BASE_MODULE_BLOCKED_WORKSPACES = frozenset({"ERPNext Settings"})

# Standard ERPNext roles a facility admin/user receives for each enabled module.
# Every role here is inside ``FACILITY_ROLE_CEILING``.
MODULE_STANDARD_ROLES = {
	"Accounts": {
		"admin": ("Accounts Manager", "Accounts User"),
		"user": ("Accounts User",),
	},
	"Buying": {
		"admin": ("Purchase Manager", "Purchase Master Manager", "Purchase User"),
		"user": ("Purchase User",),
	},
	"Selling": {
		"admin": ("Sales Manager", "Sales Master Manager", "Sales User"),
		"user": ("Sales User",),
	},
	"Stock": {
		"admin": ("Stock Manager", "Stock User", "Item Manager"),
		"user": ("Stock User",),
	},
	"Manufacturing": {
		"admin": ("Manufacturing Manager", "Manufacturing User"),
		"user": ("Manufacturing User",),
	},
	"Projects": {
		"admin": ("Projects Manager", "Projects User"),
		"user": ("Projects User",),
	},
	"Assets": {
		"admin": ("Assets Manager", "Assets User"),
		"user": ("Assets User",),
	},
	"Quality Management": {
		"admin": ("Quality Manager", "Quality User"),
		"user": ("Quality User",),
	},
}

# Pages, reports and workspaces owned by more than one selectable module.
# A shared item stays available as long as any owning module is enabled.
SHARED_ITEM_MODULES = {
	# Verified against the installed Page/Report/Workspace data: each target
	# keeps its own module plus every selectable module whose workspace,
	# sidebar or core DocType flow brings the user to it.
	"doctype": {
		# Buying dashboard charts and reports (Material Request Analysis,
		# Purchase Receipt Trends / Top Suppliers) read these Stock-owned
		# transactions, and the Buying flow raises them from Purchase Orders.
		"Material Request": frozenset({"Buying", "Stock"}),
		"Purchase Receipt": frozenset({"Buying", "Stock"}),
		# Selling's Top Customers chart uses the Delivery Note Trends report
		# (Stock) and delivery is part of the Selling flow.
		"Delivery Note": frozenset({"Selling", "Stock"}),
	},
	"page": {
		"permission-manager": frozenset({"Core", "Setup", "Users"}),
		"point-of-sale": frozenset({"Accounts", "Selling"}),
		"sales-funnel": frozenset({"CRM", "Selling"}),
	},
	"report": {
		"Accounts Payable": frozenset({"Accounts", "Buying"}),
		"Accounts Payable Summary": frozenset({"Accounts", "Buying"}),
		"Accounts Receivable": frozenset({"Accounts", "Selling"}),
		"Accounts Receivable Summary": frozenset({"Accounts", "Selling"}),
		"Address And Contacts": frozenset({"Buying", "Selling"}),
		"Asset Depreciation Ledger": frozenset({"Accounts", "Assets"}),
		"Asset Depreciations and Balances": frozenset({"Accounts", "Assets"}),
		"Audit System Hooks": frozenset({"Build", "Custom"}),
		"BOM Search": frozenset({"Manufacturing", "Stock"}),
		"Billed Items To Be Received": frozenset({"Accounts", "Buying"}),
		"Customer Credit Balance": frozenset({"Accounts", "Selling"}),
		"Delivery Note Trends": frozenset({"Selling", "Stock"}),
		"Database Storage Usage By Tables": frozenset({"Core", "System"}),
		"Document Share Report": frozenset({"Core", "Users"}),
		"Electronic Invoice Register": frozenset({"Accounts", "Regional"}),
		"Gross Profit": frozenset({"Accounts", "Selling"}),
		"IRS 1099": frozenset({"Accounts", "Regional"}),
		"Item Wise Consumption": frozenset({"Buying", "Stock"}),
		"Item-wise Purchase Register": frozenset({"Accounts", "Buying"}),
		"Item-wise Sales Register": frozenset({"Accounts", "Selling"}),
		"Items To Be Requested": frozenset({"Buying", "Stock"}),
		"Maintenance Schedules": frozenset({"Maintenance", "Quality Management"}),
		"Permitted Documents For User": frozenset({"Core", "Users"}),
		"Prepared Report Analytics": frozenset({"Core", "System"}),
		"Purchase Invoice Trends": frozenset({"Accounts", "Buying"}),
		"Purchase Receipt Trends": frozenset({"Buying", "Stock"}),
		"Purchase Register": frozenset({"Accounts", "Buying"}),
		"Quality Inspection Summary": frozenset({"Manufacturing", "Quality Management"}),
		"Received Items To Be Billed": frozenset({"Accounts", "Buying"}),
		"Sales Analytics": frozenset({"CRM", "Selling"}),
		"Sales Invoice Trends": frozenset({"Accounts", "Selling"}),
		"Sales Partners Commission": frozenset({"Accounts", "Selling"}),
		"Sales Register": frozenset({"Accounts", "Selling"}),
		"Subcontracted Items To Be Delivered": frozenset({"Manufacturing", "Subcontracting"}),
		"Subcontracted Raw Materials To Be Received": frozenset({"Manufacturing", "Subcontracting"}),
		"Subcontracting Inward Order Summary": frozenset({"Manufacturing", "Subcontracting"}),
		"Supplier Ledger Summary": frozenset({"Accounts", "Buying"}),
		"UAE VAT 201": frozenset({"Accounts", "Regional"}),
		"User Doctype Permissions": frozenset({"Core", "Users"}),
		"VAT Audit Report": frozenset({"Accounts", "Regional"}),
	},
	"workspace": {},
}

# Masters/configuration that a module needs even if the module owning the
# master is disabled.  Example: an Accounts-only facility can still create
# Customers, Suppliers and Items for invoices, while the Selling/Buying/Stock
# workspaces and their transactions stay blocked.
SUPPORT_DOCTYPES_BY_MODULE = {
	"Accounts": frozenset(
		{
			"Account",
			"Brand",
			"Buying Settings",
			"Cost Center",
			"Customer",
			"Customer Group",
			"Item",
			"Item Group",
			"Item Price",
			"Item Tax Template",
			"Location",
			"Mode of Payment",
			"Payment Term",
			"Payment Terms Template",
			"Price List",
			"Projects Settings",
			"Purchase Taxes and Charges Template",
			"Sales Taxes and Charges Template",
			"Selling Settings",
			"Stock Settings",
			"Supplier",
			"Supplier Group",
			"Tax Category",
			"Tax Withholding Category",
			"Tax Withholding Group",
			"Territory",
			"UOM",
			"Warehouse",
		}
	),
	"Selling": frozenset(
		{
			"Address",
			"Brand",
			"Contact",
			"Cost Center",
			"Customer",
			"Customer Group",
			"Item",
			"Item Group",
			"Item Price",
			"Mode of Payment",
			"Payment Term",
			"Payment Terms Template",
			"Price List",
			"Sales Taxes and Charges Template",
			"Territory",
			"UOM",
		}
	),
	"Buying": frozenset(
		{
			"Address",
			"Brand",
			"Contact",
			"Cost Center",
			"Item",
			"Item Group",
			"Item Price",
			"Mode of Payment",
			"Payment Term",
			"Payment Terms Template",
			"Price List",
			"Purchase Taxes and Charges Template",
			"Supplier",
			"Supplier Group",
			"UOM",
		}
	),
	"Stock": frozenset(
		{
			"Address",
			"Batch",
			"Brand",
			"Contact",
			"Item",
			"Item Alternative",
			"Item Group",
			"Item Lead Time",
			"Item Manufacturer",
			"Item Price",
			"Price List",
			"Serial No",
			"UOM",
			"Warehouse",
		}
	),
	"Manufacturing": frozenset(
		{
			"BOM",
			"Item",
			"Item Group",
			"Item Price",
			"Operation",
			"Plant Floor",
			"Price List",
			"Quality Inspection Template",
			"UOM",
			"Warehouse",
			"Workstation",
			"Workstation Type",
		}
	),
	"Projects": frozenset(
		{
			"Cost Center",
			"Customer",
			"Employee",
			"Item",
			"Item Price",
			"Price List",
			"Project",
			"Supplier",
			"Task",
			"Timesheet",
			"UOM",
		}
	),
	"Assets": frozenset(
		{
			"Asset",
			"Asset Category",
			"Asset Shift Factor",
			"Cost Center",
			"Employee",
			"Item",
			"Item Price",
			"Location",
			"Price List",
			"UOM",
		}
	),
	"Support": frozenset(
		{
			"Address",
			"Contact",
			"Customer",
			"Email Account",
			"Issue Priority",
			"Issue Type",
			"Service Level Agreement",
		}
	),
	"CRM": frozenset(
		{
			"Address",
			"Appointment",
			"Campaign",
			"Competitor",
			"Contact",
			"Contract",
			"Contract Template",
			"Customer",
			"Email Campaign",
			"Lead",
			"Market Segment",
			"Opportunity",
			"Opportunity Lost Reason",
			"Opportunity Type",
			"Prospect",
			"Sales Stage",
			"Territory",
		}
	),
	"Maintenance": frozenset(
		{
			"Asset",
			"Asset Category",
			"Asset Maintenance",
			"Asset Maintenance Log",
			"Asset Maintenance Team",
			"Employee",
			"Maintenance Schedule",
			"Maintenance Visit",
		}
	),
	"Subcontracting": frozenset(
		{
			"BOM",
			"Item",
			"Item Group",
			"Price List",
			"Supplier",
			"UOM",
			"Warehouse",
		}
	),
	"Telephony": frozenset({"Call Log", "Employee"}),
	"Integrations": frozenset(),
}

MANAGE_MODULES_ROLES = frozenset({"HealthBuk Superadmin", "System Manager"})


def _cache() -> dict:
	try:
		return frappe.local.healthbuk_cache
	except AttributeError:
		frappe.local.healthbuk_cache = {}
		return frappe.local.healthbuk_cache


def clear_module_cache():
	frappe.local.healthbuk_cache = {}


def get_doctype_module(doctype: str) -> str | None:
	if not doctype:
		return None
	try:
		return frappe.get_meta(doctype).module
	except Exception:
		return None


def _item_modules_map(item_type: str) -> dict[str, str]:
	doctype = {"page": "Page", "report": "Report", "workspace": "Workspace"}.get(item_type)
	if not doctype:
		return {}
	cache = _cache()
	key = f"module_map::{item_type}"
	if key in cache:
		return cache[key]
	try:
		rows = frappe.get_all(
			doctype,
			fields=["name", "module"],
			limit_page_length=0,
			ignore_permissions=True,
		)
		mapping = {row.name: row.module for row in rows if row.module}
	except Exception:
		mapping = {}
	cache[key] = mapping
	return mapping


def get_owning_modules(item_type: str, name: str) -> set[str]:
	"""Return the modules that own a DocType, page, report or workspace."""
	item_type = (item_type or "").lower()
	if item_type == "doc_type":
		item_type = "doctype"
	if not name or item_type not in SHARED_ITEM_MODULES:
		return set()
	cache = _cache()
	key = f"owners::{item_type}::{name}"
	if key in cache:
		return set(cache[key])
	modules = set()
	module = (
		get_doctype_module(name)
		if item_type == "doctype"
		else _item_modules_map(item_type).get(name)
	)
	if module:
		modules.add(module)
	modules.update(SHARED_ITEM_MODULES[item_type].get(name, ()))
	result = {module for module in modules if module}
	cache[key] = frozenset(result)
	return set(result)


def _is_shared_support_doctype(doctype: str, owners: set[str]) -> bool:
	"""Whether another module brings users to ``doctype`` as a shared master."""
	for module in SUPPORT_DOCTYPES_BY_MODULE:
		if module in owners:
			continue
		if doctype in SUPPORT_DOCTYPES_BY_MODULE.get(module, ()):
			return True
	return False


def base_module_item_allowed(item_type: str, name: str | None) -> bool:
	"""Base/core items are available unless they are platform-only."""
	item_type = (item_type or "").lower()
	if not name:
		return False
	if item_type == "page":
		return name not in BASE_MODULE_BLOCKED_PAGES
	if item_type == "report":
		return name not in BASE_MODULE_BLOCKED_REPORTS
	if item_type == "workspace":
		return name not in BASE_MODULE_BLOCKED_WORKSPACES
	return True


def facility_supports_module(module: str | None, modules: set[str]) -> bool:
	"""D1 rule for an item whose owning module is known."""
	if not module:
		return True
	if module in SELECTABLE_MODULE_SET:
		return module in modules
	if module in NON_SELECTABLE_BUSINESS_MODULES:
		return False
	# Setup, System and other base infrastructure follow the Setup rules.
	return True


def get_required_module_roles(modules: set[str], is_admin: bool, is_user: bool) -> set[str]:
	roles = set()
	for module in modules or ():
		mapping = MODULE_STANDARD_ROLES.get(module)
		if not mapping:
			continue
		if is_admin:
			roles.update(mapping["admin"])
		elif is_user:
			roles.update(mapping["user"])
	return roles


def facility_supports_item(
	item_type: str,
	name: str,
	company: str | None = None,
	modules: set[str] | None = None,
) -> bool:
	"""D1 rule for a page, report or workspace (and generic module items)."""
	item_type = (item_type or "").lower()
	if item_type == "doc_type":
		item_type = "doctype"
	if item_type == "doctype":
		return facility_supports_doctype(name, company, modules)
	if modules is None:
		modules = get_facility_modules(company)
	owners = get_owning_modules(item_type, name)
	if not owners:
		return True
	if any(owner in SELECTABLE_MODULE_SET for owner in owners):
		return bool(owners.intersection(modules))
	if any(owner in NON_SELECTABLE_BUSINESS_MODULES for owner in owners):
		return False
	return base_module_item_allowed(item_type, name)


def can_manage_facility_modules(user: str | None = None) -> bool:
	user = user or frappe.session.user
	if not user or user == "Guest":
		return False
	if user == "Administrator":
		return True
	roles = set(frappe.get_roles(user))
	if "HealthBuk Superadmin" in roles:
		return True
	if is_self_hosted() and "System Manager" in roles:
		return True
	return False


def get_facility_modules(company: str | None) -> set[str]:
	"""Modules explicitly enabled on a Facility."""
	if not company:
		return set()
	cache = _cache()
	key = f"modules::{company}"
	if key in cache:
		return set(cache[key])
	if not frappe.db.exists("Company", company):
		return set()
	rows = frappe.get_all(
		"Facility Module",
		filters={"parent": company, "parenttype": "Company", "parentfield": "enabled_modules"},
		pluck="module_name",
		ignore_permissions=True,
	)
	modules = {row for row in rows if row in SELECTABLE_MODULE_SET}
	cache[key] = frozenset(modules)
	return modules


def get_modules_map(companies=None) -> dict[str, set[str]]:
	if not companies:
		companies = frappe.get_all("Company", pluck="name", ignore_permissions=True)
	companies = list(companies)
	key = "modules_map"
	cache = _cache()
	cached = cache.get(key)
	if cached is not None and set(cached.keys()) >= set(companies):
		return {company: set(cached.get(company, ())) for company in companies}

	rows = frappe.get_all(
		"Facility Module",
		filters={
			"parent": ("in", companies or [""]),
			"parenttype": "Company",
			"parentfield": "enabled_modules",
		},
		fields=["parent", "module_name"],
		ignore_permissions=True,
	)
	result = {company: set() for company in companies}
	for row in rows:
		if row.module_name in SELECTABLE_MODULE_SET:
			result.setdefault(row.parent, set()).add(row.module_name)
	cache[key] = {company: frozenset(value) for company, value in result.items()}
	return result


def get_facilities_with_module(module: str, companies=None) -> set[str]:
	if not module or module not in SELECTABLE_MODULE_SET:
		return set(companies or frappe.get_all("Company", pluck="name", ignore_permissions=True))
	modules_by_company = get_modules_map(companies)
	return {company for company, modules in modules_by_company.items() if module in modules}


def facility_supports_doctype_for_modules(doctype: str, modules: set[str]) -> bool:
	"""Pure D1 check for a DocType against a set of enabled modules."""
	if not doctype:
		return True
	owners = get_owning_modules("doctype", doctype)
	if not owners:
		return True
	if any(owner in SELECTABLE_MODULE_SET for owner in owners):
		if owners.intersection(modules):
			return True
		if _is_shared_support_doctype(doctype, owners):
			return True
		for enabled in modules:
			if doctype in SUPPORT_DOCTYPES_BY_MODULE.get(enabled, ()):
				return True
		return False
	if any(owner in NON_SELECTABLE_BUSINESS_MODULES for owner in owners):
		if _is_shared_support_doctype(doctype, owners):
			return True
		for enabled in modules:
			if doctype in SUPPORT_DOCTYPES_BY_MODULE.get(enabled, ()):
				return True
		return False
	return True


def facility_supports_doctype(doctype: str, company: str, modules: set[str] | None = None) -> bool:
	"""Whether ``company`` may use ``doctype`` under its enabled modules.

	This is the single D1 entry point for DocType checks: shared masters stay
	open, otherwise an enabled module must own the DocType or bring the user to
	it through its support list.
	"""
	if modules is None:
		modules = get_facility_modules(company)
	return facility_supports_doctype_for_modules(doctype, modules)


def facility_has_module(module: str | None, company: str | None) -> bool:
	if not module or module not in SELECTABLE_MODULE_SET:
		return True
	if not company:
		return False
	return module in get_facility_modules(company)


def validate_facility_modules(doc, method=None):
	"""Validate and default the ``enabled_modules`` child table on Company."""
	if doc.doctype != "Company":
		return
	rows = doc.get("enabled_modules") or []
	seen = set()
	for row in rows:
		module = (row.get("module_name") or "").strip()
		if not module or module not in SELECTABLE_MODULE_SET:
			frappe.throw(
				frappe._("Select a valid module for the facility."),
				frappe.ValidationError,
			)
		if module in seen:
			frappe.throw(
				frappe._("Module {0} is selected more than once.").format(module),
				frappe.ValidationError,
			)
		seen.add(module)
		row.module_name = module

	if doc.is_new() and not rows:
		doc.append("enabled_modules", {"module_name": "Accounts"})

	previous = doc.get_doc_before_save()
	before_modules = (
		{row.module_name for row in previous.get("enabled_modules") or []} if previous else set()
	)
	after_modules = {row.module_name for row in doc.get("enabled_modules") or []}
	if (
		not doc.is_new()
		and previous
		and not can_manage_facility_modules(frappe.session.user)
		and not getattr(frappe.flags, "healthbuk_skip_module_auth", False)
	):
		if before_modules != after_modules:
			frappe.throw(
				frappe._("Only the CashBuk superadmin can change a facility's modules."),
				frappe.PermissionError,
			)
	if doc.is_new() or before_modules != after_modules:
		doc.flags.healthbuk_modules_changed = True


def get_enabled_modules_for_companies(companies) -> set[str]:
	companies = set(companies or [])
	modules = set()
	for company in companies:
		modules.update(get_facility_modules(company))
	return modules
