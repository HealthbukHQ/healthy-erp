# Copyright (c) 2026, Frappe Technologies Pvt. Ltd. and contributors
# For license information, please see license.txt

"""HealthBuk facility module entitlements.

The platform superadmin chooses which ERPNext modules a Facility (Company)
may use.  ``Accounts`` is offered by default but can be removed.  Everything
outside ``SELECTABLE_MODULES`` is base infrastructure and is always present.

The check is deliberately split in two:

* ``facility_allows_doctype`` tells whether a Facility may use the module a
  DocType belongs to.  Supporting masters that an enabled module needs
  (Customer, Supplier, Item, taxes, payment terms, ...) remain reachable even
  when the module that owns them is switched off.
* The tenancy layer in :mod:`erpnext.healthbuk_tenancy` turns these answers
  into SQL query criteria, document permission checks and request guards.
"""

from __future__ import annotations

import frappe

from erpnext.healthbuk import is_self_hosted

SELECTABLE_MODULES = (
	"Accounts",
	"Assets",
	"Buying",
	"CRM",
	"Integrations",
	"Maintenance",
	"Manufacturing",
	"Projects",
	"Quality Management",
	"Selling",
	"Stock",
	"Subcontracting",
	"Support",
	"Telephony",
)

SELECTABLE_MODULE_SET = frozenset(SELECTABLE_MODULES)
DEFAULT_FACILITY_MODULES = ("Accounts",)

# Masters/configuration that a module needs even if the module owning the
# master is disabled.  Example: an Accounts-only facility can still create
# Customers, Suppliers and Items for invoices, while the Selling/Buying/Stock
# workspaces and their transactions stay blocked.
SUPPORT_DOCTYPES_BY_MODULE = {
	"Accounts": frozenset(
		{
			"Account",
			"Brand",
			"Cost Center",
			"Customer",
			"Customer Group",
			"Item",
			"Item Group",
			"Item Price",
			"Item Tax Template",
			"Mode of Payment",
			"Payment Term",
			"Payment Terms Template",
			"Price List",
			"Purchase Taxes and Charges Template",
			"Sales Taxes and Charges Template",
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


def facility_supports_doctype(doctype: str, company: str, modules: set[str] | None = None) -> bool:
	"""Whether ``company`` may use ``doctype`` under its enabled modules."""
	module = get_doctype_module(doctype)
	if not module or module not in SELECTABLE_MODULE_SET:
		return True
	if modules is None:
		modules = get_facility_modules(company)
	if module in modules:
		return True
	for enabled in modules:
		if doctype in SUPPORT_DOCTYPES_BY_MODULE.get(enabled, ()):
			return True
	return False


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
	if (
		not doc.is_new()
		and previous
		and not can_manage_facility_modules(frappe.session.user)
		and not getattr(frappe.flags, "healthbuk_skip_module_auth", False)
	):
		before = {row.module_name for row in previous.get("enabled_modules") or []}
		after = {row.module_name for row in doc.get("enabled_modules") or []}
		if before != after:
			frappe.throw(
				frappe._("Only the HealthBuk superadmin can change a facility's modules."),
				frappe.PermissionError,
			)


def get_enabled_modules_for_companies(companies) -> set[str]:
	companies = set(companies or [])
	modules = set()
	for company in companies:
		modules.update(get_facility_modules(company))
	return modules
