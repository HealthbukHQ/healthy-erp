# Copyright (c) 2026, Frappe Technologies Pvt. Ltd. and contributors
# For license information, please see license.txt

"""CashBuk bootstrap setup for a single-facility ERPNext site.

This module creates the master data and per-company defaults needed by
HealthManager/CashBuk integrations. One ERPNext site represents one facility
(one Company): there is no facility selection or tenancy layer here.
"""

from __future__ import annotations

import re

import frappe
from frappe import _
from frappe.utils import cint

INTEGRATION_FIELDS = {
	"Sales Invoice": {"insert_after": "naming_series", "allow_on_submit": 1},
	"Payment Entry": {"insert_after": "naming_series", "allow_on_submit": 1},
	"Purchase Invoice": {"insert_after": "naming_series", "allow_on_submit": 1},
	"Item": {"insert_after": "item_code"},
	"Cost Center": {"insert_after": "cost_center_name"},
	"Branch": {"insert_after": "branch"},
}

BILL_TYPE_FIELD = "healthbuk_bill_type"
BILL_TYPE_DOCTYPES = ("Sales Invoice", "Purchase Invoice")

COMPANY_INTEGRATION_FIELDS = (
	{
		"fieldname": "cb_integration_tab",
		"fieldtype": "Tab Break",
		"label": "Integration",
		"insert_after": "registration_details",
	},
	{
		"fieldname": "integration_user",
		"fieldtype": "Data",
		"label": "Integration User",
		"insert_after": "cb_integration_tab",
		"read_only": 1,
		"no_copy": 1,
	},
	{
		"fieldname": "integration_email",
		"fieldtype": "Data",
		"label": "Integration Email",
		"insert_after": "integration_user",
		"read_only": 1,
		"no_copy": 1,
	},
	{
		"fieldname": "integration_public_key",
		"fieldtype": "Data",
		"label": "Integration Public Key",
		"insert_after": "integration_email",
		"read_only": 1,
		"no_copy": 1,
	},
	{
		"fieldname": "integration_secret_key",
		"fieldtype": "Password",
		"label": "Integration Secret Key",
		"insert_after": "integration_public_key",
		"hidden": 0,
		"read_only": 1,
		"no_copy": 1,
		"description": "Stored encrypted. Use Regenerate Keys to generate a new secret.",
	},
)

REVENUE_CATEGORIES = (
	"General Bill",
	"Medication Bill",
	"Lab Bill",
	"Radiology Bill",
	"Deposit",
	"Debt Recovery",
)
EXPENSE_CATEGORIES = ("Refund",)
SERVICE_ITEM_CATEGORIES = REVENUE_CATEGORIES + EXPENSE_CATEGORIES
BILL_TYPE_MIXED = "Mixed"
BILL_TYPE_OPTIONS = (*SERVICE_ITEM_CATEGORIES, BILL_TYPE_MIXED)

ROOT_ITEM_GROUP = "All Item Groups"
PRODUCT_ITEM_GROUP = "Products"
PRODUCT_UOM = "Nos"
SERVICE_ITEM_TAG_PREFIX = "healthbuk-service:"

MODES_OF_PAYMENT = (
	{"mode_of_payment": "Cash", "type": "Cash", "account_kind": "cash"},
	{"mode_of_payment": "Bank", "type": "Bank", "account_kind": "bank"},
	{"mode_of_payment": "Mobile Money", "type": "Bank", "account_kind": "bank"},
	{"mode_of_payment": "Cheque", "type": "Bank", "account_kind": "bank"},
)

CASH_PATIENT_NAME = "Cash Patient"
REFUND_VENDOR_NAME = "HealthBuk Refund Vendor"

INTEGRATION_USER_DOMAIN = "cashbuk.com"
DEFAULT_INTEGRATION_ROLES = (
	"System Manager",
	"Accounts Manager",
	"Sales Manager",
	"Purchase Manager",
	"Stock Manager",
	"Item Manager",
)


def _get_default_integration_roles() -> list[str]:
	"""Mirror Frappe setup wizard default roles so the integration user has full access."""
	try:
		from frappe.permissions import AUTOMATIC_ROLES
	except Exception:
		AUTOMATIC_ROLES = {"Guest", "All", "Desk User"}

	skip_roles = {"Administrator", "Customer", "Supplier", "Partner", "Employee"}.union(AUTOMATIC_ROLES)
	roles = [r for r in frappe.get_all("Role", pluck="name") if r not in skip_roles]
	if "System Manager" not in roles and frappe.db.exists("Role", "System Manager"):
		roles.append("System Manager")
	return roles or list(DEFAULT_INTEGRATION_ROLES)

INTEGRATION_ID_UNIQUE_DOCTYPES = (
	"Sales Invoice",
	"Purchase Invoice",
	"Payment Entry",
	"Branch",
	"Cost Center",
	"Item",
)


# ---------------------------------------------------------------------------
# Entry points
# ---------------------------------------------------------------------------


def after_install(args=None):
	"""Install hook: create shared CashBuk masters."""
	ensure_shared_setup()
	ensure_integration_id_uniqueness_indexes()
	ensure_company_setup_for_all_companies()


def after_migrate():
	"""Migrate hook: keep shared and company CashBuk defaults in sync."""
	ensure_shared_setup()
	ensure_integration_id_uniqueness_indexes()
	ensure_company_setup_for_all_companies()


def after_setup_wizard(args=None):
	"""Setup wizard hook: ensure the newly created company is bootstrap-ready."""
	ensure_shared_setup()
	company = _company_from_setup_args(args)
	cash_patient_name = _arg(args, "cashbuk_cash_patient_name") or CASH_PATIENT_NAME
	refund_vendor_name = _arg(args, "cashbuk_refund_vendor_name") or REFUND_VENDOR_NAME
	if company:
		ensure_company_setup(
			company,
			cash_patient_name=cash_patient_name,
			refund_vendor_name=refund_vendor_name,
		)
		ensure_integration_user(company)
	else:
		ensure_company_setup_for_all_companies(
			cash_patient_name=cash_patient_name,
			refund_vendor_name=refund_vendor_name,
		)
		for company_name in frappe.get_all("Company", pluck="name", ignore_permissions=True):
			ensure_integration_user(company_name)


def on_company_update(doc, method=None):
	"""Company hook: idempotently ensure per-company defaults."""
	if not doc or not getattr(doc, "name", None):
		return
	ensure_shared_setup()
	ensure_company_setup(doc.name)


def ensure_shared_setup():
	"""Create shared masters required by CashBuk sync."""
	ensure_integration_id_fields()
	ensure_bill_type_fields()
	ensure_company_integration_fields()
	ensure_shared_modes_of_payment()
	ensure_shared_item_groups()
	ensure_uom(PRODUCT_UOM, must_be_whole_number=1)
	ensure_shared_service_items()


def ensure_company_setup_for_all_companies(
	cash_patient_name: str | None = None, refund_vendor_name: str | None = None
):
	for company in frappe.get_all("Company", pluck="name", ignore_permissions=True):
		ensure_company_setup(
			company,
			cash_patient_name=cash_patient_name,
			refund_vendor_name=refund_vendor_name,
		)


def ensure_company_setup(
	company: str,
	cash_patient_name: str | None = None,
	refund_vendor_name: str | None = None,
):
	"""Idempotently provision the records the site needs for CashBuk sync."""
	if not company or not frappe.db.exists("Company", company):
		return
	ensure_integration_id_fields()
	ensure_bill_type_fields()
	ensure_company_integration_fields()
	ensure_shared_modes_of_payment()
	ensure_product_defaults()
	ensure_shared_service_items()
	ensure_company_mode_of_payment_accounts(company)
	ensure_facility_parties(
		company,
		cash_patient_name=cash_patient_name,
		refund_vendor_name=refund_vendor_name,
	)


def ensure_facility_erp_setup(company: str):
	"""Compatibility alias for the per-company setup entry point."""
	return ensure_company_setup(company)


def ensure_shared_revenue_items():
	"""Compatibility alias for shared revenue/expense service items."""
	return ensure_shared_service_items()


def _company_from_setup_args(args) -> str | None:
	if not args:
		return None
	if isinstance(args, str):
		return args
	if isinstance(args, dict):
		return args.get("company_name") or args.get("company") or args.get("name")
	return getattr(args, "company_name", None) or getattr(args, "company", None)


def _arg(args, key: str):
	if not args or not key:
		return None
	if isinstance(args, dict):
		return args.get(key)
	return getattr(args, key, None)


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
			if not frappe.db.has_column(doctype, "integration_id"):
				frappe.reload_doctype(doctype, force=True)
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
		frappe.clear_cache()
		for doctype in fields:
			if not frappe.db.has_column(doctype, "integration_id"):
				frappe.reload_doctype(doctype, force=True)


def ensure_bill_type_fields():
	"""Add the indexed bill type field to invoices for reporting and list filters."""
	from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

	options = "\n".join(BILL_TYPE_OPTIONS)
	fields = {}
	changed_doctypes = set()
	for doctype in BILL_TYPE_DOCTYPES:
		if not frappe.db.exists("DocType", doctype):
			continue
		meta = frappe.get_meta(doctype)
		insert_after = "integration_id" if meta.get_field("integration_id") else "naming_series"
		desired = {
			"fieldname": BILL_TYPE_FIELD,
			"fieldtype": "Select",
			"label": "Bill Type",
			"insert_after": insert_after,
			"options": options,
			"in_standard_filter": 1,
			"search_index": 1,
			"allow_on_submit": 1,
			"no_copy": 1,
		}
		existing = frappe.db.get_value(
			"Custom Field", {"dt": doctype, "fieldname": BILL_TYPE_FIELD}, "name"
		)
		if existing:
			updates = {
				key: value
				for key, value in desired.items()
				if key != "fieldname" and frappe.db.get_value("Custom Field", existing, key) != value
			}
			if updates:
				frappe.db.set_value("Custom Field", existing, updates, update_modified=False)
				changed_doctypes.add(doctype)
			if not frappe.db.has_column(doctype, BILL_TYPE_FIELD):
				frappe.reload_doctype(doctype, force=True)
			continue
		fields[doctype] = [desired]
		changed_doctypes.add(doctype)
	if fields:
		create_custom_fields(fields, ignore_validate=True)
	for doctype in changed_doctypes:
		if not frappe.db.has_column(doctype, BILL_TYPE_FIELD):
			frappe.reload_doctype(doctype, force=True)
	if changed_doctypes:
		frappe.clear_cache()


def ensure_company_integration_fields():
	"""Add/update the CashBuk integration fields on Company."""
	from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

	if not frappe.db.exists("DocType", "Company"):
		return

	changed = False

	# migrate earlier section break to a dedicated tab
	old = frappe.db.get_value("Custom Field", {"dt": "Company", "fieldname": "cb_integration_section"}, "name")
	if old:
		frappe.db.set_value(
			"Custom Field",
			old,
			{
				"fieldname": "cb_integration_tab",
				"fieldtype": "Tab Break",
				"label": "Integration",
				"insert_after": "registration_details",
			},
			update_modified=False,
		)
		changed = True

	for spec in COMPANY_INTEGRATION_FIELDS:
		meta = frappe.get_meta("Company", cached=False)
		existing = frappe.db.get_value(
			"Custom Field", {"dt": "Company", "fieldname": spec["fieldname"]}, "name"
		)
		if existing:
			updates = {}
			for key, value in spec.items():
				if key == "fieldname":
					continue
				if frappe.db.get_value("Custom Field", existing, key) != value:
					updates[key] = value
			if updates:
				frappe.db.set_value("Custom Field", existing, updates, update_modified=False)
				changed = True
			continue

		field = dict(spec)
		if not meta.get_field(field.get("insert_after")):
			field["insert_after"] = "company_name" if meta.get_field("company_name") else None
		create_custom_fields({"Company": [field]}, ignore_validate=True)
		changed = True

	if changed:
		frappe.clear_cache(doctype="Company")


# ---------------------------------------------------------------------------
# Shared item groups, items and product defaults
# ---------------------------------------------------------------------------


def _insert_doc(doc):
	doc.flags.ignore_permissions = True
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
	return _insert_doc(doc).name


def ensure_uom(uom_name: str, must_be_whole_number: int = 0):
	if frappe.db.exists("UOM", uom_name):
		return uom_name
	doc = frappe.get_doc(
		{
			"doctype": "UOM",
			"uom_name": uom_name,
			"enabled": 1,
			"must_be_whole_number": 1 if must_be_whole_number else 0,
		}
	)
	return _insert_doc(doc).name


def service_item_integration_id(category: str) -> str:
	slug = re.sub(r"[^a-z0-9]+", "-", category.lower()).strip("-")
	return f"{SERVICE_ITEM_TAG_PREFIX}{slug}"


def _bill_type_by_integration_id() -> dict[str, str]:
	return {service_item_integration_id(category): category for category in SERVICE_ITEM_CATEGORIES}


def derive_bill_type(items) -> str | None:
	"""Derive the HealthManager bill type from the service items on an invoice."""
	item_codes = []
	for row in items or []:
		if isinstance(row, dict):
			code = row.get("item_code") or row.get("item_name")
		else:
			code = getattr(row, "item_code", None) or row
		if code and code not in item_codes:
			item_codes.append(code)
	if not item_codes:
		return None

	rows = frappe.get_all(
		"Item",
		filters={"name": ["in", item_codes]},
		fields=["name", "item_code", "integration_id", "item_group"],
		ignore_permissions=True,
	)
	items_by_code = {}
	for row in rows:
		items_by_code[row.name] = row
		if row.item_code:
			items_by_code.setdefault(row.item_code, row)

	tag_map = _bill_type_by_integration_id()
	categories = []
	for code in item_codes:
		row = items_by_code.get(code)
		category = None
		if row:
			category = tag_map.get(row.get("integration_id"))
			if not category and row.get("item_group") in SERVICE_ITEM_CATEGORIES:
				category = row.get("item_group")
		if not category and code in SERVICE_ITEM_CATEGORIES:
			category = code
		if category and category not in categories:
			categories.append(category)
	if not categories:
		return None
	if len(categories) > 1:
		return BILL_TYPE_MIXED
	return categories[0]


def backfill_bill_types():
	"""Populate HealthBuk bill type on existing invoices from their service items."""
	ensure_bill_type_fields()
	for doctype in BILL_TYPE_DOCTYPES:
		if not frappe.db.has_column(doctype, BILL_TYPE_FIELD):
			continue
		names = frappe.get_all(
			doctype,
			filters={BILL_TYPE_FIELD: ["is", "not set"]},
			pluck="name",
			ignore_permissions=True,
		)
		if not names:
			continue
		item_doctype = f"{doctype} Item"
		for start in range(0, len(names), 500):
			batch = names[start : start + 500]
			item_rows = frappe.get_all(
				item_doctype,
				filters={"parent": ["in", batch]},
				fields=["parent", "item_code", "item_group", "idx"],
				order_by="parent asc, idx asc",
				ignore_permissions=True,
			)
			by_parent = {}
			for row in item_rows:
				by_parent.setdefault(row.parent, []).append(row)
			for name in batch:
				items = by_parent.get(name)
				if not items:
					continue
				bill_type = derive_bill_type(items)
				if bill_type:
					frappe.db.set_value(doctype, name, BILL_TYPE_FIELD, bill_type, update_modified=False)


def ensure_shared_item_groups():
	ensure_item_group(ROOT_ITEM_GROUP, parent_item_group="", is_group=1)
	ensure_item_group(PRODUCT_ITEM_GROUP, parent_item_group=ROOT_ITEM_GROUP, is_group=0)
	for category in SERVICE_ITEM_CATEGORIES:
		ensure_item_group(category, parent_item_group=ROOT_ITEM_GROUP, is_group=0)


def _ensure_service_item_code(category: str) -> str:
	"""Use the category code when free; never touch an unrelated product Item."""
	if not frappe.db.exists("Item", category):
		return category
	base = f"HealthBuk Service - {category}"
	candidate = base[:140]
	counter = 2
	while frappe.db.exists("Item", candidate):
		suffix = f" {counter}"
		candidate = f"{base[: 140 - len(suffix)]}{suffix}"
		counter += 1
	return candidate


def ensure_shared_service_items():
	ensure_integration_id_fields()
	ensure_shared_item_groups()
	ensure_uom(PRODUCT_UOM, must_be_whole_number=1)
	for category in SERVICE_ITEM_CATEGORIES:
		tag = service_item_integration_id(category)
		is_expense = category in EXPENSE_CATEGORIES
		values = {
			"item_name": category,
			"item_group": category,
			"stock_uom": PRODUCT_UOM,
			"is_stock_item": 0,
			"is_sales_item": 0 if is_expense else 1,
			"is_purchase_item": 1,
			"include_item_in_manufacturing": 0,
			"grant_commission": 0,
			"disabled": 0,
		}
		existing = frappe.db.get_value("Item", {"integration_id": tag}, "name")
		if existing:
			doc = frappe.get_doc("Item", existing)
			changed = False
			for fieldname, value in values.items():
				if doc.get(fieldname) != value:
					doc.set(fieldname, value)
					changed = True
			if changed:
				doc.flags.ignore_permissions = True
				doc.save(ignore_permissions=True)
			continue
		item_code = _ensure_service_item_code(category)
		doc = frappe.get_doc(
			{
				"doctype": "Item",
				"item_code": item_code,
				"integration_id": tag,
				**values,
			}
		)
		_insert_doc(doc)


def ensure_product_defaults():
	"""Seed the fallback Item Group and UOM used for synced products."""
	ensure_shared_item_groups()
	ensure_uom(PRODUCT_UOM, must_be_whole_number=1)


def get_service_item_name(category: str) -> str | None:
	tag = service_item_integration_id(category)
	name = frappe.db.get_value("Item", {"integration_id": tag}, "name")
	if name:
		return name
	return category if frappe.db.exists("Item", category) else None


def get_shared_service_items() -> list[dict]:
	rows = []
	for category in SERVICE_ITEM_CATEGORIES:
		row = frappe.db.get_value(
			"Item",
			{"integration_id": service_item_integration_id(category)},
			[
				"name",
				"item_name",
				"item_group",
				"stock_uom",
				"is_stock_item",
				"is_sales_item",
				"is_purchase_item",
			],
			as_dict=True,
		)
		if row:
			rows.append(
				{
					"name": row.name,
					"item_code": row.name,
					"item_name": row.item_name,
					"item_group": row.item_group,
					"stock_uom": row.stock_uom,
					"is_stock_item": bool(row.is_stock_item),
					"is_sales_item": bool(row.is_sales_item),
					"is_purchase_item": bool(row.is_purchase_item),
					"category": category,
					"kind": "expense" if category in EXPENSE_CATEGORIES else "revenue",
				}
			)
	return rows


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
			_insert_doc(doc)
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
	if row.account_type not in ("Bank", "Cash"):
		return None
	return account_name


def _find_company_account(company: str, account_types: tuple[str, ...]) -> str | None:
	for account_type in account_types:
		account = frappe.db.get_value(
			"Account",
			{"company": company, "account_type": account_type, "is_group": 0, "disabled": 0},
			"name",
			order_by="name asc",
		)
		if account:
			return account
	return None


def _find_company_account_by_root_type(company: str, root_types: tuple[str, ...]) -> str | None:
	rows = frappe.get_all(
		"Account",
		filters={
			"company": company,
			"is_group": 0,
			"disabled": 0,
			"root_type": ["in", list(root_types)],
		},
		pluck="name",
		order_by="name asc",
		limit=1,
		ignore_permissions=True,
	)
	return rows[0] if rows else None


def get_default_payment_account(company: str, account_kind: str = "cash") -> str | None:
	"""Return the company's account to use for a Mode of Payment row."""
	if not frappe.db.exists("Company", company):
		return None
	from erpnext.accounts.default_accounts import get_default_account

	default_cash = get_default_account(company, "CASH")
	default_bank = get_default_account(company, "BANK")
	if account_kind == "cash":
		candidates = (
			default_cash,
			default_bank,
			_find_company_account(company, ("Cash",)),
			_find_company_account(company, ("Bank",)),
		)
	else:
		candidates = (
			default_bank,
			default_cash,
			_find_company_account(company, ("Bank",)),
			_find_company_account(company, ("Cash",)),
		)
	for candidate in candidates:
		account = _valid_payment_account(candidate, company)
		if account:
			return account
	return _find_company_account(company, ("Bank", "Cash"))


def ensure_company_mode_of_payment_accounts(company: str):
	"""Ensure every shared Mode of Payment has a valid row for this company."""
	if not frappe.db.exists("Company", company):
		return
	ensure_shared_modes_of_payment()
	for spec in MODES_OF_PAYMENT:
		mode_name = spec["mode_of_payment"]
		if not frappe.db.exists("Mode of Payment", mode_name):
			continue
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
			mode.append("accounts", {"company": company, "default_account": account})
		mode.flags.ignore_permissions = True
		mode.save(ignore_permissions=True)


def get_facility_mode_accounts(company: str) -> list[dict]:
	"""Return the shared modes with this company's default account rows."""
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


def get_company_account_defaults(company: str) -> dict:
	"""Return the company's default ledgers for payments and invoices."""
	from erpnext.accounts.default_accounts import get_default_account

	field_map = {
		"default_receivable_account": "RECEIVABLE",
		"default_payable_account": "PAYABLE",
		"default_income_account": "INCOME",
		"default_expense_account": "COST_OF_GOODS_SOLD",
		"default_cash_account": "CASH",
		"default_bank_account": "BANK",
	}
	values = {fieldname: get_default_account(company, purpose) for fieldname, purpose in field_map.items()}
	fallbacks = {
		"default_receivable_account": ("Receivable",),
		"default_payable_account": ("Payable",),
		"default_income_account": ("Income Account",),
		"default_expense_account": ("Expense Account", "Cost of Goods Sold"),
		"default_cash_account": ("Cash",),
		"default_bank_account": ("Bank",),
	}
	for fieldname, account_types in fallbacks.items():
		if not values.get(fieldname):
			values[fieldname] = _find_company_account(company, account_types)
	if not values.get("default_income_account"):
		values["default_income_account"] = _find_company_account_by_root_type(company, ("Income",))
	if not values.get("default_expense_account"):
		values["default_expense_account"] = _find_company_account_by_root_type(company, ("Expense",))
	return values


def get_company_root_cost_center(company: str) -> str | None:
	"""Return the group Cost Center that branch Cost Centers hang under."""
	root = frappe.db.get_value(
		"Cost Center",
		{"company": company, "is_group": 1},
		"name",
		order_by="lft asc",
	)
	if root:
		return root
	abbr = frappe.db.get_value("Company", company, "abbr") or company
	fallback = f"{company} - {abbr}"
	return fallback if frappe.db.exists("Cost Center", fallback) else None


# ---------------------------------------------------------------------------
# Company parties: Cash Patient and HealthBuk Refund Vendor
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
		_insert_doc(root)
	if not frappe.db.exists(doctype, preferred):
		doc = frappe.get_doc(
			{
				"doctype": doctype,
				name_field: preferred,
				"is_group": 0,
				parent_field: root_name,
			}
		)
		_insert_doc(doc)
	return preferred


def _default_territory() -> str | None:
	for name in ("All Territories", "Rest Of The World"):
		if frappe.db.exists("Territory", name):
			return name
	return frappe.db.get_value("Territory", {}, "name")


def _party_display_field(doctype: str) -> str:
	return "customer_name" if doctype == "Customer" else "supplier_name"


def find_facility_party(doctype: str, display_name: str, company: str | None = None) -> str | None:
	"""Find an existing party by display name, honouring legacy company restrictions."""
	display_field = _party_display_field(doctype)
	rows = frappe.get_all(
		doctype,
		filters={display_field: display_name},
		fields=["name", "restrict_to_companies"],
		order_by="creation asc",
		ignore_permissions=True,
	)
	for row in rows:
		if not row.restrict_to_companies:
			return row.name
		if company and frappe.db.exists(
			"Company Restriction",
			{
				"parent": row.name,
				"parenttype": doctype,
				"parentfield": "allowed_companies",
				"company": company,
			},
		):
			return row.name
	return None


def get_facility_party(doctype: str, display_name: str, company: str) -> str:
	existing = find_facility_party(doctype, display_name, company)
	if existing:
		return existing

	abbr = frappe.db.get_value("Company", company, "abbr") or company
	desired_name = display_name
	counter = 2
	while frappe.db.exists(doctype, desired_name):
		desired_name = f"{display_name} - {abbr}" if counter == 2 else f"{display_name} - {abbr} - {counter}"
		counter += 1

	if doctype == "Customer":
		payload = {
			"doctype": "Customer",
			"customer_name": display_name,
			"customer_type": "Individual",
			"customer_group": _default_leaf_group(
				"Customer Group", "customer_group_name", "All Customer Groups", "Individual"
			),
		}
		territory = _default_territory()
		if territory:
			payload["territory"] = territory
	else:
		payload = {
			"doctype": "Supplier",
			"supplier_name": display_name,
			"supplier_type": "Company",
			"supplier_group": _default_leaf_group(
				"Supplier Group", "supplier_group_name", "All Supplier Groups", "Services"
			),
		}

	doc = frappe.get_doc(payload)
	doc.flags.ignore_permissions = True
	doc.insert(ignore_permissions=True, set_name=desired_name)
	return doc.name


def _rename_default_party(doctype: str, name: str, fieldname: str, desired: str, default_name: str):
	"""Rename only untouched default-named records during setup customization."""
	if not desired or desired == default_name:
		return name
	current = frappe.db.get_value(doctype, name, fieldname)
	if current != default_name:
		return name
	if name == default_name and not frappe.db.exists(doctype, desired):
		try:
			name = frappe.rename_doc(
				doctype, name, desired, force=True, ignore_permissions=True
			)
		except Exception:
			frappe.log_error(title=f"CashBuk {doctype} rename skipped", message=frappe.get_traceback())
	frappe.db.set_value(doctype, name, fieldname, desired, update_modified=False)
	return name


def ensure_cash_patient(company: str, customer_name: str | None = None):
	desired = (customer_name or CASH_PATIENT_NAME).strip() or CASH_PATIENT_NAME
	existing = find_facility_party("Customer", desired, company)
	if existing:
		return existing
	if desired != CASH_PATIENT_NAME:
		default_patient = find_facility_party("Customer", CASH_PATIENT_NAME, company)
		if default_patient:
			return _rename_default_party(
				"Customer", default_patient, "customer_name", desired, CASH_PATIENT_NAME
			)
	return get_facility_party("Customer", desired, company)


def ensure_refund_vendor(company: str, supplier_name: str | None = None):
	desired = (supplier_name or REFUND_VENDOR_NAME).strip() or REFUND_VENDOR_NAME
	existing = find_facility_party("Supplier", desired, company)
	if existing:
		return existing
	if desired != REFUND_VENDOR_NAME:
		default_vendor = find_facility_party("Supplier", REFUND_VENDOR_NAME, company)
		if default_vendor:
			return _rename_default_party(
				"Supplier", default_vendor, "supplier_name", desired, REFUND_VENDOR_NAME
			)
	return get_facility_party("Supplier", desired, company)


def get_facility_customer(company: str, customer_name: str | None = None) -> str:
	return ensure_cash_patient(company, customer_name=customer_name)


def get_facility_supplier(company: str, supplier_name: str | None = None) -> str:
	return ensure_refund_vendor(company, supplier_name=supplier_name)


def ensure_facility_parties(
	company: str,
	cash_patient_name: str | None = None,
	refund_vendor_name: str | None = None,
):
	if not frappe.db.exists("Company", company):
		return
	ensure_cash_patient(company, customer_name=cash_patient_name)
	ensure_refund_vendor(company, supplier_name=refund_vendor_name)


def ensure_facility_parties_legacy(company: str):
	"""Compatibility wrapper used by older callers."""
	return ensure_facility_parties(company)


# ---------------------------------------------------------------------------
# Site company resolution (one site = one company)
# ---------------------------------------------------------------------------


def get_site_company_or_none() -> str | None:
	default = frappe.db.get_single_value("Global Defaults", "default_company")
	if default and frappe.db.exists("Company", default):
		return default
	rows = frappe.get_all("Company", pluck="name", order_by="creation asc", limit=1)
	return rows[0] if rows else None


def get_site_company(company: str | None = None) -> str:
	"""Return the site's single company, validating an explicit company argument."""
	site_company = get_site_company_or_none()
	if not site_company:
		frappe.throw(_("No Company exists on this site."), frappe.ValidationError)
	if company:
		if not frappe.db.exists("Company", company):
			frappe.throw(_("Company {0} does not exist.").format(company), frappe.ValidationError)
		if company != site_company:
			frappe.throw(
				_("Company {0} is not the company for this site ({1}).").format(
					company, site_company
				),
				frappe.PermissionError,
			)
		return company
	return site_company


# ---------------------------------------------------------------------------
# Integration ID uniqueness (per company for company-scoped doctypes)
# ---------------------------------------------------------------------------


def _integration_id_index_name(doctype: str) -> str:
	# MariaDB index names are per-table; Postgres names are schema-scoped. Keep stable & short.
	return f"hb_integration_id_company_{frappe.scrub(doctype)}"[:63]


def _has_integration_id_index(doctype: str) -> bool:
	table = f"tab{doctype}"
	index_name = _integration_id_index_name(doctype)
	if frappe.db.db_type == "postgres":
		return bool(
			frappe.db.sql(
				"""select 1 from pg_indexes where tablename=%s and indexname=%s limit 1""",
				(table, index_name),
			)
		)
	rows = frappe.db.sql(f"SHOW INDEX FROM `{table}` WHERE Key_name=%s", (index_name,))
	return bool(rows)


def _integration_id_conflicts(doctype: str):
	table = f"tab{doctype}"
	meta = frappe.get_meta(doctype)
	if not meta.get_field("integration_id"):
		return []
	name_agg = "string_agg(name::text, ',')" if frappe.db.db_type == "postgres" else "group_concat(name)"
	null_empty = "coalesce(integration_id, '')" if frappe.db.db_type == "postgres" else "ifnull(integration_id, '')"
	from_clause = f'"{table}"' if frappe.db.db_type == "postgres" else f"`{table}`"
	if meta.get_field("company"):
		return frappe.db.sql(
			f"""
			select company, integration_id, count(*) as count, {name_agg} as names
			from {from_clause}
			where {null_empty} != ''
			group by company, integration_id
			having count(*) > 1
			""",
			as_dict=True,
		)
	return frappe.db.sql(
		f"""
		select integration_id, count(*) as count, {name_agg} as names
		from {from_clause}
		where {null_empty} != ''
		group by integration_id
		having count(*) > 1
		""",
		as_dict=True,
	)


def audit_integration_id_uniqueness() -> list[dict]:
	conflicts = []
	for doctype in INTEGRATION_ID_UNIQUE_DOCTYPES:
		if not frappe.db.exists("DocType", doctype):
			continue
		meta = frappe.get_meta(doctype)
		if not meta.get_field("integration_id"):
			continue
		for row in _integration_id_conflicts(doctype):
			conflicts.append({"doctype": doctype, **row})
	return conflicts


def ensure_integration_id_uniqueness_indexes():
	"""Create unique DB indexes for integration_id after auditing duplicates.

	For company-scoped doctypes uniqueness is (company, integration_id).
	For Item (shared master) uniqueness is global on integration_id.
	"""
	ensure_integration_id_fields()
	for doctype in INTEGRATION_ID_UNIQUE_DOCTYPES:
		if not frappe.db.exists("DocType", doctype):
			continue
		meta = frappe.get_meta(doctype)
		if not meta.get_field("integration_id"):
			continue
		table = f"tab{doctype}"
		if frappe.db.db_type == "postgres":
			frappe.db.sql(f'update "{table}" set integration_id = null where integration_id = \'\'')
		else:
			frappe.db.sql(f"update `{table}` set integration_id = null where integration_id = ''")

	conflicts = audit_integration_id_uniqueness()
	if conflicts:
		details = "; ".join(
			f"{row['doctype']} {row.get('company') or '-'} integration_id={row.get('integration_id')} names={row.get('names')}"
			for row in conflicts[:20]
		)
		frappe.throw(
			_("Cannot enforce integration_id uniqueness; resolve duplicates first: {0}").format(details),
			frappe.ValidationError,
		)

	for doctype in INTEGRATION_ID_UNIQUE_DOCTYPES:
		if not frappe.db.exists("DocType", doctype):
			continue
		meta = frappe.get_meta(doctype)
		if not meta.get_field("integration_id"):
			continue
		table = f"tab{doctype}"
		index_name = _integration_id_index_name(doctype)
		if _has_integration_id_index(doctype):
			continue
		has_company = bool(meta.get_field("company"))
		if frappe.db.db_type == "postgres":
			if has_company:
				frappe.db.sql_ddl(
					f'CREATE UNIQUE INDEX "{index_name}" ON "{table}" ("company", "integration_id") '
					f"WHERE integration_id IS NOT NULL AND integration_id <> ''"
				)
			else:
				frappe.db.sql_ddl(
					f'CREATE UNIQUE INDEX "{index_name}" ON "{table}" ("integration_id") '
					f"WHERE integration_id IS NOT NULL AND integration_id <> ''"
				)
		else:
			columns = ("company", "integration_id") if has_company else ("integration_id",)
			try:
				frappe.db.add_unique(doctype, list(columns), constraint_name=index_name)
			except Exception:
				cols = ", ".join(f"`{c}`" for c in columns)
				frappe.db.sql_ddl(f"ALTER TABLE `{table}` ADD UNIQUE INDEX `{index_name}` ({cols})")


def validate_integration_id_uniqueness(doc, method=None):
	integration_id = getattr(doc, "integration_id", None)
	if integration_id is None:
		return
	integration_id = str(integration_id).strip()
	if not integration_id:
		if doc.get("integration_id") == "":
			doc.integration_id = None
		return
	if doc.doctype not in INTEGRATION_ID_UNIQUE_DOCTYPES:
		return
	meta = frappe.get_meta(doc.doctype)
	if not meta.get_field("integration_id"):
		return

	filters = {"integration_id": integration_id}
	if doc.name:
		filters["name"] = ["!=", doc.name]
	if meta.get_field("company") and doc.get("company"):
		filters["company"] = doc.company
	elif meta.get_field("company") and not doc.get("company"):
		return

	existing = frappe.db.get_value(doc.doctype, filters, "name")
	if existing:
		if doc.get("company"):
			frappe.throw(
				_("{0} integration_id {1} is already used by {2} in company {3}.").format(
					doc.doctype, integration_id, existing, doc.company
				),
				frappe.DuplicateEntryError,
			)
		frappe.throw(
			_("{0} integration_id {1} is already used by {2}.").format(
				doc.doctype, integration_id, existing
			),
			frappe.DuplicateEntryError,
		)


# ---------------------------------------------------------------------------
# Integration user (minimal backend bootstrap, no tenancy/UI)
# ---------------------------------------------------------------------------


def _slugify(value: str) -> str:
	slug = re.sub(r"[^a-z0-9-]+", "-", (value or "").lower()).strip("-")
	return re.sub(r"-{2,}", "-", slug) or "facility"


def integration_user_email(company: str) -> str:
	abbr = frappe.db.get_value("Company", company, "abbr") or company
	return f"{_slugify(abbr)}-integration@{INTEGRATION_USER_DOMAIN}"


def is_integration_user(user: str | None = None) -> bool:
	user = user or frappe.session.user
	if not user or user == "Guest":
		return False
	if not frappe.db.exists("DocType", "Company"):
		return False
	if not frappe.get_meta("Company").get_field("integration_user"):
		return False
	return bool(frappe.db.exists("Company", {"integration_user": user}))


def _ensure_user_enabled(user_doc):
	if user_doc.enabled:
		return
	user_doc.enabled = 1


def _ensure_user_roles(user_doc, desired_roles) -> bool:
	existing_roles = {row.role for row in user_doc.get("roles") or []}
	changed = False
	for role in desired_roles:
		if not frappe.db.exists("Role", role) or role in existing_roles:
			continue
		user_doc.append("roles", {"role": role})
		changed = True
	return changed


def _ensure_company_user_permission(user: str, company: str):
	from frappe.permissions import add_user_permission

	rows = frappe.get_all(
		"User Permission",
		filters={"user": user, "allow": "Company"},
		fields=["name", "for_value", "is_default"],
		ignore_permissions=True,
	)
	matching = next((row for row in rows if row.for_value == company), None)
	if not matching:
		add_user_permission("Company", company, user, ignore_permissions=True, is_default=1)
	elif not matching.is_default:
		frappe.db.set_value(
			"User Permission", matching.name, "is_default", 1, update_modified=False
		)
	frappe.defaults.set_user_default("company", company, user=user)


def _store_company_integration_credentials(
	company: str, user: str, email: str, api_key: str, api_secret: str
):
	from frappe.utils.password import set_encrypted_password

	masked_secret = "*" * len(api_secret or "")
	current = (
		frappe.db.get_value(
			"Company",
			company,
			["integration_user", "integration_email", "integration_public_key", "integration_secret_key"],
			as_dict=True,
		)
		or {}
	)
	if (
		current.get("integration_user") == user
		and current.get("integration_email") == email
		and current.get("integration_public_key") == api_key
		and (current.get("integration_secret_key") or None) == (masked_secret or None)
	):
		return

	set_encrypted_password("Company", company, api_secret, "integration_secret_key")
	frappe.db.set_value(
		"Company",
		company,
		{
			"integration_user": user,
			"integration_email": email,
			"integration_public_key": api_key,
			"integration_secret_key": masked_secret or None,
		},
		update_modified=False,
	)
	try:
		frappe.clear_document_cache("Company", company)
	except Exception:
		pass


def _get_user_api_credentials(user: str) -> tuple[str | None, str | None]:
	from frappe.utils.password import get_decrypted_password

	api_key = frappe.db.get_value("User", user, "api_key")
	api_secret = get_decrypted_password("User", user, "api_secret", raise_exception=False)
	return api_key, api_secret


def ensure_integration_user(
	company: str | None = None, roles: tuple[str, ...] | None = None, rotate: bool = False
) -> dict:
	"""Create/update the site's dedicated integration user and return credentials.

	Idempotent: re-running keeps the same user and API key/secret unless
	``rotate=True``. Credentials are also stored on the Company (secret encrypted
	in ``__Auth``) and never logged.
	"""
	company = get_site_company(company)
	ensure_company_integration_fields()
	email = integration_user_email(company)
	company_doc = frappe.get_cached_doc("Company", company)
	first_name = (company_doc.abbr or company_doc.company_name or "CashBuk").strip()[:140]

	changed = False
	user_name = email if frappe.db.exists("User", email) else frappe.db.get_value("User", {"email": email}, "name")
	if user_name:
		user = frappe.get_doc("User", user_name)
		if user.email != email:
			user.email = email
			changed = True
		if not user.enabled:
			_ensure_user_enabled(user)
			changed = True
		if user.first_name != first_name:
			user.first_name = first_name
			changed = True
		if not user.enabled or user.user_type != "System User":
			user.user_type = "System User"
			changed = True
	else:
		user = frappe.get_doc(
			{
				"doctype": "User",
				"email": email,
				"first_name": first_name,
				"last_name": "Integration",
				"enabled": 1,
				"user_type": "System User",
				"send_welcome_email": 0,
			}
		)
		user.flags.ignore_permissions = True
		user.insert(ignore_permissions=True)

	desired_roles = tuple(roles or _get_default_integration_roles())
	if _ensure_user_roles(user, desired_roles):
		changed = True
	if changed:
		user.flags.ignore_permissions = True
		user.save(ignore_permissions=True)

	api_key, api_secret = _get_user_api_credentials(user.name)
	if rotate or not api_key or not api_secret:
		api_key = frappe.generate_hash(length=16)
		api_secret = frappe.generate_hash(length=32)
		user.api_key = api_key
		user.api_secret = api_secret
		user.flags.ignore_permissions = True
		user.save(ignore_permissions=True)

	_ensure_company_user_permission(user.name, company)
	_store_company_integration_credentials(company, user.name, email, api_key, api_secret)

	try:
		frappe.cache.hdel("roles", user.name)
		frappe.cache.hdel("user_permissions", user.name)
		frappe.cache.hdel("bootinfo", user.name)
	except Exception:
		pass

	return {
		"company": company,
		"user": user.name,
		"email": email,
		"api_key": api_key,
		"api_secret": api_secret,
		"url": frappe.utils.get_url(),
		"message": "Integration user is ready. Store the credentials securely.",
	}


@frappe.whitelist()
def get_integration_credentials(company: str | None = None, rotate: int | bool = 0) -> dict:
	"""Return the site integration credentials; Administrator/System Manager only."""
	user = frappe.session.user
	if user != "Administrator" and "System Manager" not in frappe.get_roles(user):
		frappe.throw(
			_("Only an administrator can view or rotate integration credentials."),
			frappe.PermissionError,
		)
	return ensure_integration_user(company=company, rotate=cint(rotate))
