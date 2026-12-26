# Copyright (c) 2026, Frappe Technologies Pvt. Ltd. and contributors
# For license information, please see license.txt

"""HealthBuk ERP master data and per-facility setup for HealthManager sync.

The class of setup here is shared platform data (integration fields, revenue
item groups/items, product defaults and Modes of Payment) plus the small set of
records every facility needs before an external app can post accounting
documents (the ``Cash Patient`` Customer, ``HealthBuk Refund Vendor`` Supplier
and the facility's Mode of Payment Account rows).
"""

from __future__ import annotations

from contextlib import contextmanager

import frappe
from frappe import _

INTEGRATION_FIELDS = {
	"Sales Invoice": {"insert_after": "naming_series", "allow_on_submit": 1},
	"Payment Entry": {"insert_after": "naming_series", "allow_on_submit": 1},
	"Purchase Invoice": {"insert_after": "naming_series", "allow_on_submit": 1},
	"Item": {"insert_after": "item_code"},
	"Cost Center": {"insert_after": "cost_center_name"},
}

REVENUE_CATEGORIES = (
	"General Bill",
	"Medication Bill",
	"Lab Bill",
	"Radiology Bill",
	"Deposit",
	"Debt Recovery",
)

ROOT_ITEM_GROUP = "All Item Groups"
PRODUCT_ITEM_GROUP = "Products"
PRODUCT_UOM = "Nos"

MODES_OF_PAYMENT = (
	{"mode_of_payment": "Cash", "type": "Cash", "account_kind": "cash"},
	{"mode_of_payment": "Bank", "type": "Bank", "account_kind": "bank"},
	{"mode_of_payment": "Mobile Money", "type": "Bank", "account_kind": "bank"},
	{"mode_of_payment": "Cheque", "type": "Bank", "account_kind": "bank"},
)

CASH_PATIENT_NAME = "Cash Patient"
REFUND_VENDOR_NAME = "HealthBuk Refund Vendor"


@contextmanager
def _skip_tenancy_policy():
	previous = getattr(frappe.flags, "healthbuk_skip_policy", False)
	frappe.flags.healthbuk_skip_policy = True
	try:
		yield
	finally:
		frappe.flags.healthbuk_skip_policy = previous


# ---------------------------------------------------------------------------
# Custom fields
# ---------------------------------------------------------------------------


def ensure_integration_id_fields():
	"""Add the ``integration_id`` custom field used for idempotent sync."""
	from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

	fields = {}
	for doctype, spec in INTEGRATION_FIELDS.items():
		if not frappe.db.exists("DocType", doctype):
			continue
		meta = frappe.get_meta(doctype)
		if meta.get_field("integration_id"):
			continue
		insert_after = spec.get("insert_after")
		if not meta.get_field(insert_after):
			insert_after = next((field.fieldname for field in meta.fields), None)
		custom_field = {
			"fieldname": "integration_id",
			"fieldtype": "Data",
			"label": "Integration ID",
			"insert_after": insert_after,
			"in_standard_filter": 1,
			"search_index": 1,
			"no_copy": 1,
		}
		if spec.get("allow_on_submit"):
			custom_field["allow_on_submit"] = 1
		fields[doctype] = [custom_field]
	if fields:
		create_custom_fields(fields, ignore_validate=True)


# ---------------------------------------------------------------------------
# Shared item groups, items and product defaults
# ---------------------------------------------------------------------------


def _insert_shared_doc(doc):
	doc.flags.ignore_permissions = True
	with _skip_tenancy_policy():
		doc.insert(ignore_permissions=True)
	return doc


def ensure_item_group(item_group_name: str, parent_item_group: str | None = None, is_group: int = 0):
	if frappe.db.exists("Item Group", item_group_name):
		return item_group_name
	doc = frappe.get_doc(
		{
			"doctype": "Item Group",
			"item_group_name": item_group_name,
			"parent_item_group": parent_item_group or "",
			"is_group": is_group,
		}
	)
	_insert_shared_doc(doc)
	return doc.name


def ensure_uom(uom_name: str):
	if frappe.db.exists("UOM", uom_name):
		return uom_name
	doc = frappe.get_doc(
		{
			"doctype": "UOM",
			"uom_name": uom_name,
			"enabled": 1,
			"must_be_whole_number": 1,
		}
	)
	_insert_shared_doc(doc)
	return doc.name


def ensure_shared_item_groups():
	ensure_item_group(ROOT_ITEM_GROUP, parent_item_group="", is_group=1)
	ensure_item_group(PRODUCT_ITEM_GROUP, parent_item_group=ROOT_ITEM_GROUP, is_group=0)
	for category in REVENUE_CATEGORIES:
		ensure_item_group(category, parent_item_group=ROOT_ITEM_GROUP, is_group=0)


def ensure_shared_service_items():
	for category in REVENUE_CATEGORIES:
		values = {
			"item_name": category,
			"item_group": category,
			"stock_uom": PRODUCT_UOM,
			"is_stock_item": 0,
			"is_sales_item": 1,
			"is_purchase_item": 1,
			"include_item_in_manufacturing": 0,
			"grant_commission": 0,
			"disabled": 0,
			"restrict_to_companies": 0,
		}
		if frappe.db.exists("Item", category):
			doc = frappe.get_doc("Item", category)
			changed = False
			for fieldname in (
				"item_name",
				"item_group",
				"stock_uom",
				"is_stock_item",
				"is_sales_item",
				"is_purchase_item",
				"include_item_in_manufacturing",
				"grant_commission",
				"disabled",
			):
				if doc.get(fieldname) != values[fieldname]:
					doc.set(fieldname, values[fieldname])
					changed = True
			if doc.get("restrict_to_companies"):
				doc.set("restrict_to_companies", 0)
				doc.set("allowed_companies", [])
				changed = True
			if changed:
				doc.flags.ignore_permissions = True
				with _skip_tenancy_policy():
					doc.save(ignore_permissions=True)
			continue
		doc = frappe.get_doc({"doctype": "Item", "item_code": category, **values})
		_insert_shared_doc(doc)


def ensure_product_defaults():
	"""Seed the fallback Item Group and UOM used for synced products."""
	ensure_shared_item_groups()
	ensure_uom(PRODUCT_UOM)


def ensure_shared_revenue_items():
	ensure_shared_item_groups()
	ensure_uom(PRODUCT_UOM)
	ensure_shared_service_items()


# ---------------------------------------------------------------------------
# Modes of Payment and per-company accounts
# ---------------------------------------------------------------------------


def ensure_shared_modes_of_payment():
	for spec in MODES_OF_PAYMENT:
		name = spec["mode_of_payment"]
		if not frappe.db.exists("Mode of Payment", name):
			doc = frappe.get_doc(
				{
					"doctype": "Mode of Payment",
					"mode_of_payment": name,
					"type": spec["type"],
					"enabled": 1,
				}
			)
			_insert_shared_doc(doc)
			continue
		current = frappe.db.get_value("Mode of Payment", name, ["enabled", "type"], as_dict=True)
		updates = {}
		if not current.enabled:
			updates["enabled"] = 1
		if not current.type:
			updates["type"] = spec["type"]
		if updates:
			frappe.db.set_value("Mode of Payment", name, updates, update_modified=False)


def _valid_payment_account(account_name: str | None, company: str) -> str | None:
	if not account_name:
		return None
	row = frappe.db.get_value(
		"Account",
		account_name,
		["company", "is_group", "account_type", "disabled"],
		as_dict=True,
	)
	if not row or row.company != company or row.is_group or row.disabled:
		return None
	if row.account_type not in ("Bank", "Cash", "Receivable"):
		return None
	return account_name


def _find_company_account(company: str, account_types: tuple[str, ...]) -> str | None:
	rows = frappe.get_all(
		"Account",
		filters={
			"company": company,
			"is_group": 0,
			"disabled": 0,
			"account_type": ["in", list(account_types)],
		},
		pluck="name",
		order_by="name asc",
		limit=1,
		ignore_permissions=True,
	)
	return rows[0] if rows else None


def get_default_payment_account(company: str, account_kind: str = "cash") -> str | None:
	"""Return the facility's account to use for a Mode of Payment row."""
	company_doc = frappe.db.get_value(
		"Company",
		company,
		["default_cash_account", "default_bank_account"],
		as_dict=True,
	)
	if not company_doc:
		return None
	if account_kind == "cash":
		candidates = (
			company_doc.default_cash_account,
			company_doc.default_bank_account,
			_find_company_account(company, ("Cash",)),
			_find_company_account(company, ("Bank",)),
		)
	else:
		candidates = (
			company_doc.default_bank_account,
			company_doc.default_cash_account,
			_find_company_account(company, ("Bank",)),
			_find_company_account(company, ("Cash",)),
		)
	for candidate in candidates:
		account = _valid_payment_account(candidate, company)
		if account:
			return account
	return _find_company_account(company, ("Bank", "Cash", "Receivable"))


def ensure_company_mode_of_payment_accounts(company: str):
	"""Ensure every shared Mode of Payment has a row for this facility."""
	if not frappe.db.exists("Company", company):
		return
	ensure_shared_modes_of_payment()
	for spec in MODES_OF_PAYMENT:
		mode_name = spec["mode_of_payment"]
		account = get_default_payment_account(company, spec.get("account_kind", "cash"))
		if not account:
			continue
		mode = frappe.get_doc("Mode of Payment", mode_name)
		existing = next((row for row in mode.accounts or [] if row.company == company), None)
		if existing:
			if _valid_payment_account(existing.default_account, company):
				continue
			existing.default_account = account
		else:
			mode.append(
				"accounts",
				{"company": company, "default_account": account},
			)
		mode.flags.ignore_permissions = True
		with _skip_tenancy_policy():
			mode.save(ignore_permissions=True)


# ---------------------------------------------------------------------------
# Facility parties: Cash Patient and HealthBuk Refund Vendor
# ---------------------------------------------------------------------------


def _default_leaf_group(doctype: str, name_field: str, root_name: str, preferred: str) -> str | None:
	rows = frappe.get_all(
		doctype,
		filters={"is_group": 0},
		fields=["name", name_field],
		order_by="name asc",
		ignore_permissions=True,
	)
	names = {row.get(name_field) or row.name for row in rows}
	if preferred in names:
		return preferred
	if rows:
		return rows[0].get(name_field) or rows[0].name
	# A clean site without setup-wizard fixtures still needs a leaf group.
	parent_field = "parent_customer_group" if doctype == "Customer Group" else "parent_supplier_group"
	if not frappe.db.exists(doctype, root_name):
		root = frappe.get_doc(
			{
				"doctype": doctype,
				name_field: root_name,
				"is_group": 1,
				parent_field: "",
			}
		)
		_insert_shared_doc(root)
	if not frappe.db.exists(doctype, preferred):
		doc = frappe.get_doc(
			{
				"doctype": doctype,
				name_field: preferred,
				"is_group": 0,
				parent_field: root_name,
			}
		)
		_insert_shared_doc(doc)
	return preferred


def _default_territory() -> str | None:
	if frappe.db.exists("Territory", "All Territories"):
		return "All Territories"
	row = frappe.get_all("Territory", filters={"is_group": 0}, pluck="name", limit=1, ignore_permissions=True)
	return row[0] if row else None


def _party_display_field(doctype: str) -> str:
	return "customer_name" if doctype == "Customer" else "supplier_name"


def find_facility_party(doctype: str, display_name: str, company: str) -> str | None:
	display_field = _party_display_field(doctype)
	rows = frappe.get_all(
		doctype,
		filters={"restrict_to_companies": 1, display_field: display_name},
		pluck="name",
		order_by="creation asc",
		ignore_permissions=True,
	)
	for name in rows:
		if frappe.db.exists(
			"Company Restriction",
			{
				"parent": name,
				"parenttype": doctype,
				"parentfield": "allowed_companies",
				"company": company,
			},
		):
			return name
	return None


def get_facility_party(doctype: str, display_name: str, company: str) -> str:
	existing = find_facility_party(doctype, display_name, company)
	if existing:
		return existing

	abbr = frappe.db.get_value("Company", company, "abbr") or company
	base_name = f"{display_name} - {abbr}"
	desired_name = base_name
	counter = 2
	while frappe.db.exists(doctype, desired_name):
		desired_name = f"{base_name} - {counter}"
		counter += 1

	if doctype == "Customer":
		payload = {
			"doctype": "Customer",
			"customer_name": display_name,
			"customer_group": _default_leaf_group(
				"Customer Group", "customer_group_name", "All Customer Groups", "Individual"
			),
			"restrict_to_companies": 1,
			"allowed_companies": [{"company": company}],
		}
		territory = _default_territory()
		if territory:
			payload["territory"] = territory
	else:
		payload = {
			"doctype": "Supplier",
			"supplier_name": display_name,
			"supplier_group": _default_leaf_group(
				"Supplier Group", "supplier_group_name", "All Supplier Groups", "Services"
			),
			"restrict_to_companies": 1,
			"allowed_companies": [{"company": company}],
		}

	doc = frappe.get_doc(payload)
	doc.flags.ignore_permissions = True
	with _skip_tenancy_policy():
		doc.insert(ignore_permissions=True, set_name=desired_name)
	return doc.name


def get_facility_customer(company: str) -> str:
	return get_facility_party("Customer", CASH_PATIENT_NAME, company)


def get_facility_supplier(company: str) -> str:
	return get_facility_party("Supplier", REFUND_VENDOR_NAME, company)


def ensure_facility_parties(company: str):
	if not frappe.db.exists("Company", company):
		return
	get_facility_customer(company)
	get_facility_supplier(company)


# ---------------------------------------------------------------------------
# Entry points
# ---------------------------------------------------------------------------


def ensure_facility_erp_setup(company: str):
	"""Create the per-facility records required by the ERP sync."""
	if not frappe.db.exists("Company", company):
		return
	ensure_company_mode_of_payment_accounts(company)
	ensure_facility_parties(company)


def ensure_erp_integration_setup():
	"""Idempotent setup run on install, migrate and by the migration patch."""
	ensure_integration_id_fields()
	ensure_shared_revenue_items()
	ensure_product_defaults()
	ensure_shared_modes_of_payment()
	companies = frappe.get_all(
		"Company",
		filters={"is_platform_facility": 0},
		pluck="name",
		ignore_permissions=True,
	)
	for company in companies:
		ensure_facility_erp_setup(company)


def sync_company_erp_setup(doc, method=None):
	"""Company on_update hook: keep the facility's sync masters in place."""
	if getattr(doc, "doctype", None) != "Company":
		return
	if doc.get("is_platform_facility"):
		return
	ensure_facility_erp_setup(doc.name)


def get_facility_mode_accounts(company: str) -> list[dict]:
	"""Return the four shared modes with this facility's default account."""
	rows = []
	for spec in MODES_OF_PAYMENT:
		mode_name = spec["mode_of_payment"]
		mode_row = frappe.db.get_value(
			"Mode of Payment", mode_name, ["name", "type", "enabled"], as_dict=True
		)
		if not mode_row:
			continue
		account = frappe.db.get_value(
			"Mode of Payment Account",
			{"parent": mode_name, "company": company},
			"default_account",
		)
		rows.append(
			{
				"name": mode_row.name,
				"type": mode_row.type,
				"enabled": bool(mode_row.enabled),
				"default_account": account,
			}
		)
	return rows


def get_shared_service_items() -> list[dict]:
	rows = []
	for category in REVENUE_CATEGORIES:
		row = frappe.db.get_value(
			"Item",
			category,
			["name", "item_name", "item_group", "stock_uom", "is_stock_item"],
			as_dict=True,
		)
		if row:
			rows.append(
				{
					"name": row.name,
					"item_name": row.item_name,
					"item_group": row.item_group,
					"stock_uom": row.stock_uom,
					"is_stock_item": bool(row.is_stock_item),
				}
			)
	return rows
