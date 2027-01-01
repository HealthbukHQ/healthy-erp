# Copyright (c) 2026, Frappe Technologies Pvt. Ltd. and contributors
# For license information, please see license.txt

"""CashBuk bootstrap setup for a single-facility ERPNext site.

This module creates the master data and per-company defaults needed by
HealthManager/CashBuk integrations. It is intentionally single-tenant:
one ERPNext site represents one facility (one Company).
"""

from __future__ import annotations

import re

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

INTEGRATION_USER_DOMAIN = "healthbuk.local"
DEFAULT_INTEGRATION_ROLES = (
	"Accounts Manager",
	"Sales Manager",
	"Purchase Manager",
	"Stock Manager",
	"Item Manager",
)


def after_install(args=None):
	"""Install hook: create shared CashBuk masters."""
	ensure_shared_setup()
	ensure_company_setup_for_all_companies()


def after_migrate():
	"""Migrate hook: keep shared and company CashBuk defaults in sync."""
	ensure_shared_setup()
	ensure_company_setup_for_all_companies()


def after_setup_wizard(args=None):
	"""Setup wizard hook: ensure the newly created company is bootstrap-ready."""
	ensure_shared_setup()
	company = _company_from_setup_args(args)
	cash_patient_name = _arg(args, "cashbuk_cash_patient_name") or CASH_PATIENT_NAME
	refund_vendor_name = _arg(args, "cashbuk_refund_vendor_name") or REFUND_VENDOR_NAME
	if company:
		ensure_company_setup(company, cash_patient_name=cash_patient_name, refund_vendor_name=refund_vendor_name)
	else:
		ensure_company_setup_for_all_companies(
			cash_patient_name=cash_patient_name,
			refund_vendor_name=refund_vendor_name,
		)


def on_company_update(doc, method=None):
	"""Company hook: idempotently ensure per-facility defaults."""
	if not doc or not getattr(doc, "name", None):
		return
	ensure_shared_setup()
	ensure_company_setup(doc.name)


def ensure_shared_setup():
	"""Create shared masters required by CashBuk sync."""
	ensure_integration_id_fields()
	ensure_shared_modes_of_payment()
	ensure_shared_item_groups()
	ensure_uom(PRODUCT_UOM, must_be_whole_number=1)
	ensure_shared_service_items()


def ensure_company_setup_for_all_companies(cash_patient_name: str | None = None, refund_vendor_name: str | None = None):
	for company in frappe.get_all("Company", pluck="name"):
		ensure_company_setup(company, cash_patient_name=cash_patient_name, refund_vendor_name=refund_vendor_name)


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
			order_by="is_group asc, name asc",
		)
		if account:
			return account
	return None


def _default_payment_account(company: str, account_kind: str) -> str | None:
	company_doc = frappe.get_cached_doc("Company", company)
	if account_kind == "cash":
		for fieldname in ("default_cash_account", "default_bank_account"):
			account = _valid_payment_account(company_doc.get(fieldname), company)
			if account:
				return account
		return _find_company_account(company, ("Cash", "Bank"))
	for fieldname in ("default_bank_account", "default_cash_account"):
		account = _valid_payment_account(company_doc.get(fieldname), company)
		if account:
			return account
	return _find_company_account(company, ("Bank", "Cash"))


def ensure_company_mode_of_payment_accounts(company: str):
	ensure_shared_modes_of_payment()
	for spec in MODES_OF_PAYMENT:
		name = spec["mode_of_payment"]
		if not frappe.db.exists("Mode of Payment", name):
			continue
		doc = frappe.get_doc("Mode of Payment", name)
		if any(row.company == company and row.default_account for row in doc.accounts):
			continue
		account = _default_payment_account(company, spec["account_kind"])
		if not account:
			# No company cash/bank account yet (e.g. chart of accounts not created).
			# Leave this idempotent no-op; after_migrate/company update will retry.
			continue
		doc.append("accounts", {"company": company, "default_account": account})
		doc.flags.ignore_permissions = True
		doc.save(ignore_permissions=True)


# ---------------------------------------------------------------------------
# Per-company bootstrap (Cash Patient, refund vendor, payment accounts)
# ---------------------------------------------------------------------------


def ensure_cash_patient(company: str, customer_name: str | None = None):
	customer_name = (customer_name or CASH_PATIENT_NAME).strip() or CASH_PATIENT_NAME
	existing = frappe.db.get_value("Customer", {"integration_id": CASH_PATIENT_NAME}, "name")
	if existing:
		_maybe_rename_party("Customer", existing, "customer_name", customer_name, CASH_PATIENT_NAME)
		return existing
	if frappe.db.exists("Customer", customer_name):
		# Existing manual/customer with same name but no integration tag; don't overwrite it.
		return customer_name
	customer = frappe.get_doc(
		{
			"doctype": "Customer",
			"customer_name": customer_name,
			"customer_type": "Individual",
			"customer_group": _default_customer_group(),
			"territory": _default_territory(),
			"integration_id": CASH_PATIENT_NAME,
		}
	)
	customer.flags.ignore_permissions = True
	customer.insert(ignore_permissions=True)
	return customer.name


def ensure_refund_vendor(company: str, supplier_name: str | None = None):
	supplier_name = (supplier_name or REFUND_VENDOR_NAME).strip() or REFUND_VENDOR_NAME
	existing = frappe.db.get_value("Supplier", {"integration_id": REFUND_VENDOR_NAME}, "name")
	if existing:
		_maybe_rename_party("Supplier", existing, "supplier_name", supplier_name, REFUND_VENDOR_NAME)
		return existing
	if frappe.db.exists("Supplier", supplier_name):
		# Existing manual/supplier with same name but no integration tag; don't overwrite it.
		return supplier_name
	supplier = frappe.get_doc(
		{
			"doctype": "Supplier",
			"supplier_name": supplier_name,
			"supplier_type": "Company",
			"supplier_group": _default_supplier_group(),
			"integration_id": REFUND_VENDOR_NAME,
		}
	)
	supplier.flags.ignore_permissions = True
	supplier.insert(ignore_permissions=True)
	return supplier.name


def _maybe_rename_party(doctype: str, name: str, fieldname: str, desired: str, default_name: str):
	"""Rename only untouched default-named records during setup customization."""
	if not desired or desired == default_name:
		return
	current = frappe.db.get_value(doctype, name, fieldname)
	if current != default_name or name != default_name:
		return
	if frappe.db.exists(doctype, desired):
		return
	try:
		frappe.rename_doc(doctype, name, desired, force=True, ignore_permissions=True)
	except Exception:
		# Keep bootstrap idempotent; renaming is best-effort during setup.
		frappe.log_error(title=f"CashBuk {doctype} rename skipped", message=frappe.get_traceback())


def _default_customer_group() -> str | None:
	for name in ("All Customer Groups", "Commercial", "Individual"):
		if frappe.db.exists("Customer Group", name):
			return name
	return frappe.db.get_value("Customer Group", {}, "name")


def _default_supplier_group() -> str | None:
	for name in ("All Supplier Groups", "Services", "Local"):
		if frappe.db.exists("Supplier Group", name):
			return name
	return frappe.db.get_value("Supplier Group", {}, "name")


def _default_territory() -> str | None:
	for name in ("All Territories", "Rest Of The World"):
		if frappe.db.exists("Territory", name):
			return name
	return frappe.db.get_value("Territory", {}, "name")


def ensure_company_setup(company: str, cash_patient_name: str | None = None, refund_vendor_name: str | None = None):
	"""Idempotently provision the records a facility needs for CashBuk sync."""
	if not company or not frappe.db.exists("Company", company):
		return
	ensure_integration_id_fields()
	ensure_shared_modes_of_payment()
	ensure_product_defaults()
	ensure_shared_service_items()
	ensure_company_mode_of_payment_accounts(company)
	ensure_cash_patient(company, customer_name=cash_patient_name)
	ensure_refund_vendor(company, supplier_name=refund_vendor_name)


# ---------------------------------------------------------------------------
# Integration user (minimal backend bootstrap, no tenancy/UI)
# ---------------------------------------------------------------------------


def _slugify(value: str) -> str:
	slug = re.sub(r"[^a-z0-9-]+", "-", (value or "").lower()).strip("-")
	return re.sub(r"-{2,}", "-", slug) or "facility"


def integration_user_email(company: str) -> str:
	abbr = frappe.db.get_value("Company", company, "abbr") or company
	return f"{_slugify(abbr)}-integration@{INTEGRATION_USER_DOMAIN}"


def ensure_integration_user(company: str | None = None, roles: tuple[str, ...] | None = None) -> dict:
	"""Create/update a dedicated integration user and return API credentials.

	This is a minimal backend helper for single-site deployments. It does not add
	Company UI fields and does not expose secrets in logs. The returned
	``api_secret`` is only available when a new key is generated.
	"""
	company = company or frappe.db.get_single_value("Global Defaults", "default_company")
	if not company or not frappe.db.exists("Company", company):
		frappe.throw(_("A valid Company is required to create an integration user."))

	email = integration_user_email(company)
	company_doc = frappe.get_cached_doc("Company", company)
	first_name = (company_doc.abbr or company_doc.company_name or "CashBuk").strip()[:140]

	if frappe.db.exists("User", email):
		user = frappe.get_doc("User", email)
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

	desired_roles = tuple(roles or DEFAULT_INTEGRATION_ROLES)
	existing_roles = {row.role for row in user.get("roles") or []}
	changed = False
	for role in desired_roles:
		if not frappe.db.exists("Role", role) or role in existing_roles:
			continue
		user.append("roles", {"role": role})
		changed = True
	if changed:
		user.flags.ignore_permissions = True
		user.save(ignore_permissions=True)

	api_secret = None
	if not user.api_key:
		api_secret = frappe.generate_hash(length=32)
		user.api_key = frappe.generate_hash(length=16)
		user.api_secret = api_secret
		user.flags.ignore_permissions = True
		user.save(ignore_permissions=True)

	return {
		"company": company,
		"user": user.name,
		"api_key": user.api_key,
		"api_secret": api_secret,
		"message": (
			"Integration user is ready. Store api_secret securely now; it is only returned when generated."
			if api_secret
			else "Integration user already exists. Rotate/generate a new API secret manually if needed."
		),
	}
