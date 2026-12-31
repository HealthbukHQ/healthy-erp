# Copyright (c) 2026, Frappe Technologies Pvt. Ltd. and contributors
# For license information, please see license.txt

"""CashBuk master data and per-facility setup for HealthManager sync.

The class of setup here is shared platform data (integration fields, revenue
item groups/items, product defaults and Modes of Payment) plus the small set of
records every facility needs before an external app can post accounting
documents (the ``Cash Patient`` Customer, ``HealthBuk Refund Vendor`` Supplier
and the facility's Mode of Payment Account rows).
"""

from __future__ import annotations

import re
from contextlib import contextmanager

import frappe
from frappe import _

INTEGRATION_FIELDS = {
	"Sales Invoice": {"insert_after": "naming_series", "allow_on_submit": 1},
	"Payment Entry": {"insert_after": "naming_series", "allow_on_submit": 1},
	"Purchase Invoice": {"insert_after": "naming_series", "allow_on_submit": 1},
	"Item": {"insert_after": "item_code"},
	"Cost Center": {"insert_after": "cost_center_name"},
	"Branch": {"insert_after": "branch"},
}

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
	_insert_shared_doc(doc)
	return doc.name


def service_item_integration_id(category: str) -> str:
	slug = re.sub(r"[^a-z0-9]+", "-", category.lower()).strip("-")
	return f"{SERVICE_ITEM_TAG_PREFIX}{slug}"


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
			"restrict_to_companies": 0,
		}
		existing = frappe.db.get_value("Item", {"integration_id": tag}, "name")
		if existing:
			doc = frappe.get_doc("Item", existing)
			changed = False
			for fieldname, value in values.items():
				if doc.get(fieldname) != value:
					doc.set(fieldname, value)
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
		item_code = _ensure_service_item_code(category)
		doc = frappe.get_doc(
			{
				"doctype": "Item",
				"item_code": item_code,
				"integration_id": tag,
				**values,
			}
		)
		_insert_shared_doc(doc)


def ensure_product_defaults():
	"""Seed the fallback Item Group and UOM used for synced products."""
	ensure_shared_item_groups()
	ensure_uom(PRODUCT_UOM, must_be_whole_number=1)


def ensure_shared_revenue_items():
	ensure_shared_item_groups()
	ensure_uom(PRODUCT_UOM, must_be_whole_number=1)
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
	if row.account_type not in ("Bank", "Cash"):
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
	return _find_company_account(company, ("Bank", "Cash"))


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
	ensure_integration_id_uniqueness_indexes()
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


def get_company_account_defaults(company: str) -> dict:
	"""Return the company's default ledgers for payments and invoices."""
	fields = (
		"default_receivable_account",
		"default_payable_account",
		"default_income_account",
		"default_expense_account",
		"default_cash_account",
		"default_bank_account",
	)
	company_doc = frappe.db.get_value("Company", company, list(fields), as_dict=True) or {}
	values = {fieldname: company_doc.get(fieldname) for fieldname in fields}
	# Account.account_type options, not root_type values: "Income"/"Expense" are root types
	# and never match an account_type filter.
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
	"""Return the group Cost Center that facility branch Cost Centers hang under."""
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
# Integration ID uniqueness (per company for company-scoped doctypes)
# ---------------------------------------------------------------------------

INTEGRATION_ID_UNIQUE_DOCTYPES = ("Sales Invoice", "Purchase Invoice", "Payment Entry", "Branch", "Cost Center", "Item")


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
	Empty/null integration IDs are ignored by using partial/filtered indexes where
	supported; on MariaDB/MySQL multiple NULLs are allowed but empty strings are not,
	so we normalize empties to NULL.
	"""
	ensure_integration_id_fields()
	for doctype in INTEGRATION_ID_UNIQUE_DOCTYPES:
		if not frappe.db.exists("DocType", doctype):
			continue
		meta = frappe.get_meta(doctype)
		if not meta.get_field("integration_id"):
			continue
		table = f"tab{doctype}"
		# Normalize empty strings to NULL so unique index doesn't treat them as duplicates.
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
			_("Cannot enforce HealthBuk integration_id uniqueness; resolve duplicates first: {0}").format(details),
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
			# MariaDB/MySQL: allow many NULLs, but we normalized '' to NULL above.
			columns = ("company", "integration_id") if has_company else ("integration_id",)
			try:
				frappe.db.add_unique(doctype, list(columns), constraint_name=index_name)
			except Exception:
				# Fall back to raw SQL for clarity/idempotency.
				cols = ", ".join(f"`{c}`" for c in columns)
				frappe.db.sql_ddl(f"ALTER TABLE `{table}` ADD UNIQUE INDEX `{index_name}` ({cols})")


def validate_integration_id_uniqueness(doc, method=None):
	integration_id = getattr(doc, "integration_id", None)
	if integration_id is None:
		return
	integration_id = str(integration_id).strip()
	if not integration_id:
		# Normalize empty to None so DB unique index allows multiple rows.
		if doc.get("integration_id") == "":
			doc.integration_id = None
		return
	if doc.doctype not in INTEGRATION_ID_UNIQUE_DOCTYPES:
		# Only enforce for known sync-scoped doctypes.
		return
	meta = frappe.get_meta(doc.doctype)
	if not meta.get_field("integration_id"):
		return

	filters = {"integration_id": integration_id, "name": ["!=", doc.name]}
	if meta.get_field("company") and doc.get("company"):
		filters["company"] = doc.company
	elif meta.get_field("company") and not doc.get("company"):
		# Company-scoped docs must have company; other validation will catch this.
		return

	existing = frappe.db.get_value(doc.doctype, filters, "name")
	if existing:
		if doc.get("company"):
			frappe.throw(
				_("{0} integration_id {1} is already used by {2} in facility {3}.").format(
					doc.doctype, integration_id, existing, doc.company
				),
				frappe.DuplicateEntryError,
			)
		frappe.throw(
			_("{0} integration_id {1} is already used by {2}.").format(doc.doctype, integration_id, existing),
			frappe.DuplicateEntryError,
		)
