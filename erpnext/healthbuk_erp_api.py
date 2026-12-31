# Copyright (c) 2026, Frappe Technologies Pvt. Ltd. and contributors
# For license information, please see license.txt

"""Whitelisted ERP endpoints for the HealthManager accounting sync.

Standard Frappe REST remains available for reads and normal document actions.
These methods add the sync-specific behaviour HealthManager needs: idempotent
creation keyed by ``integration_id``, create-and-submit in one request, product
Item/Cost Center provisioning for the facility integration account, and lookups
of the facility's Cash Patient, HealthBuk Refund Vendor, shared service Items
and per-company Mode of Payment accounts.
"""

from __future__ import annotations

import json
from collections.abc import Mapping

import frappe
from frappe import _
from frappe.utils import flt, nowdate

from erpnext.healthbuk_integration import is_integration_user
from erpnext.healthbuk_erp_setup import (
	CASH_PATIENT_NAME,
	EXPENSE_CATEGORIES,
	PRODUCT_ITEM_GROUP,
	PRODUCT_UOM,
	REFUND_VENDOR_NAME,
	REVENUE_CATEGORIES,
	ROOT_ITEM_GROUP,
	ensure_company_mode_of_payment_accounts,
	ensure_facility_erp_setup,
	ensure_integration_id_fields,
	ensure_item_group,
	ensure_product_defaults,
	ensure_shared_revenue_items,
	ensure_uom,
	get_company_account_defaults,
	get_company_root_cost_center,
	get_facility_customer,
	get_facility_mode_accounts,
	get_facility_supplier,
	get_shared_service_items,
)

ALLOWED_DOCTYPES = (
	"Sales Invoice",
	"Purchase Invoice",
	"Payment Entry",
	"Item",
	"Cost Center",
	"Branch",
)

NAMING_SERIES_DEFAULTS = {
	"Sales Invoice": "ACC-SINV-.YYYY.-",
	"Purchase Invoice": "ACC-PINV-.YYYY.-",
	"Payment Entry": "ACC-PAY-.YYYY.-",
}


def _as_bool(value) -> bool:
	if isinstance(value, bool):
		return value
	if value is None:
		return False
	if isinstance(value, (int, float)):
		return bool(value)
	return str(value).strip().lower() not in ("0", "false", "no", "off", "")


def _parse_json_maybe(value):
	if isinstance(value, str):
		value = value.strip()
		if not value:
			return {}
		try:
			return json.loads(value)
		except Exception:
			frappe.throw(_("The request payload is not valid JSON."), frappe.ValidationError)
	return value


def _extract_payload(data=None, kwargs: Mapping | None = None) -> dict:
	payload = {}
	if data is not None:
		parsed = _parse_json_maybe(data)
		if not isinstance(parsed, Mapping):
			frappe.throw(_("The request payload must be an object."), frappe.ValidationError)
		payload.update(parsed)
	for key, value in (kwargs or {}).items():
		if key in ("cmd", "doctype") and key not in payload:
			continue
		if key in ("_", "csrf_token"):
			continue
		payload[key] = value
	return dict(payload)


def _validate_doctype(doctype: str):
	if doctype not in ALLOWED_DOCTYPES:
		frappe.throw(
			_("Unsupported document type for CashBuk sync: {0}").format(doctype),
			frappe.ValidationError,
		)


def _resolve_company(company: str | None = None) -> str:
	from erpnext.healthbuk_tenancy import (
		get_allowed_companies,
		get_default_company_for_user,
		is_platform_admin,
	)

	user = frappe.session.user
	if not user or user == "Guest":
		frappe.throw(_("Please log in to use the ERP sync API."), frappe.PermissionError)

	if is_platform_admin(user):
		if company:
			if not frappe.db.exists("Company", company):
				frappe.throw(_("Facility {0} does not exist.").format(company))
			return company
		default = frappe.db.get_single_value("Global Defaults", "default_company")
		if default and frappe.db.exists("Company", default):
			return default
		first = frappe.get_all("Company", pluck="name", order_by="creation asc", limit=1)
		if first:
			return first[0]
		frappe.throw(_("Select a facility."), frappe.ValidationError)

	allowed = get_allowed_companies(user) or set()
	if not allowed:
		frappe.throw(_("You do not have access to any facility."), frappe.PermissionError)
	if company:
		if company not in allowed:
			frappe.throw(_("You do not have access to this facility."), frappe.PermissionError)
		return company
	default = get_default_company_for_user(user)
	if default in allowed:
		return default
	return sorted(allowed)[0]


def _can_write(doctype: str) -> bool:
	if is_integration_user(frappe.session.user):
		return True
	return bool(frappe.has_permission(doctype, "create"))


def _can_manage_setup() -> bool:
	from erpnext.healthbuk_tenancy import is_platform_admin

	user = frappe.session.user
	return bool(is_integration_user(user) or is_platform_admin(user))


def _maybe_ensure_facility_setup(company: str):
	if _can_manage_setup():
		ensure_facility_erp_setup(company)


def _check_facility_doctype(doctype: str, company: str):
	from erpnext.healthbuk_modules import facility_supports_doctype

	if not facility_supports_doctype(doctype, company):
		frappe.throw(_("This module is disabled for your facility."), frappe.PermissionError)


def _find_by_integration_id(doctype: str, integration_id: str, company: str) -> str | None:
	if not integration_id:
		return None
	if doctype == "Item":
		rows = frappe.get_all(
			"Item",
			filters={"integration_id": integration_id},
			fields=["name", "restrict_to_companies"],
			order_by="creation asc",
			ignore_permissions=True,
		)
		for row in rows:
			if not row.restrict_to_companies:
				return row.name
			if frappe.db.exists(
				"Company Restriction",
				{
					"parent": row.name,
					"parenttype": "Item",
					"parentfield": "allowed_companies",
					"company": company,
				},
			):
				return row.name
		return None
	return frappe.db.get_value(
		doctype,
		{"integration_id": integration_id, "company": company},
		"name",
	)


def _document_summary(doc) -> dict:
	return {
		"doctype": doc.doctype,
		"name": doc.name,
		"docstatus": doc.docstatus,
		"status": doc.get("status"),
		"company": doc.get("company"),
		"integration_id": doc.get("integration_id"),
		"item_code": doc.get("item_code") if doc.doctype == "Item" else None,
		"cost_center_name": doc.get("cost_center_name") if doc.doctype == "Cost Center" else None,
	}


def _prepare_item_payload(payload: dict, company: str):
	ensure_product_defaults()
	item_code = (payload.get("item_code") or payload.get("item_name") or "").strip()
	if not item_code:
		frappe.throw(_("Item Code or Item Name is required."), frappe.ValidationError)
	payload["item_code"] = item_code
	payload.setdefault("item_name", item_code)

	item_group = (payload.get("item_group") or PRODUCT_ITEM_GROUP).strip()
	if not frappe.db.exists("Item Group", item_group):
		# Nested set rejects a child under a leaf node, so only nest under
		# "Products" when it is actually a group node.
		parent = ROOT_ITEM_GROUP
		if frappe.db.exists("Item Group", {"name": PRODUCT_ITEM_GROUP, "is_group": 1}):
			parent = PRODUCT_ITEM_GROUP
		ensure_item_group(item_group, parent_item_group=parent, is_group=0)
	payload["item_group"] = item_group

	uom = (payload.get("stock_uom") or payload.get("uom") or PRODUCT_UOM).strip()
	if not frappe.db.exists("UOM", uom):
		ensure_uom(uom)
	payload["stock_uom"] = uom
	payload.pop("uom", None)
	payload.pop("company", None)
	if payload.get("integration_id") is None:
		payload.pop("integration_id", None)


def _prepare_cost_center_payload(payload: dict, company: str):
	name = (payload.get("cost_center_name") or payload.get("name") or "").strip()
	if not name:
		frappe.throw(_("Cost Center Name is required."), frappe.ValidationError)
	payload["cost_center_name"] = name
	payload.pop("name", None)
	parent = payload.get("parent_cost_center")
	if not parent:
		parent = get_company_root_cost_center(company)
	if not parent:
		frappe.throw(
			_("Facility {0} has no group Cost Center to use as parent.").format(company),
			frappe.ValidationError,
		)
	payload["parent_cost_center"] = parent
	payload.setdefault("is_group", 0)
	payload["company"] = company


def _prepare_payment_entry_payload(payload: dict, company: str):
	payment_type = payload.get("payment_type") or "Receive"
	payload["payment_type"] = payment_type
	if not payload.get("party_type") and payment_type in ("Receive", "Pay"):
		payload["party_type"] = "Customer" if payment_type == "Receive" else "Supplier"

	defaults = get_company_account_defaults(company)
	mode_account = None
	mode_of_payment = payload.get("mode_of_payment")
	if mode_of_payment:
		ensure_company_mode_of_payment_accounts(company)
		for row in get_facility_mode_accounts(company):
			if row["name"] == mode_of_payment:
				mode_account = row.get("default_account")
				break

	party_account = None
	party_type = payload.get("party_type")
	party = payload.get("party")
	if party_type and party:
		from erpnext.accounts.party import get_party_account

		try:
			party_account = get_party_account(party_type, party, company)
		except Exception:
			party_account = None

	if payment_type == "Receive":
		payload.setdefault("paid_from", party_account or defaults.get("default_receivable_account"))
		payload.setdefault(
			"paid_to",
			mode_account
			or defaults.get("default_bank_account")
			or defaults.get("default_cash_account"),
		)
	elif payment_type == "Pay":
		payload.setdefault(
			"paid_from",
			mode_account
			or defaults.get("default_bank_account")
			or defaults.get("default_cash_account"),
		)
		payload.setdefault("paid_to", party_account or defaults.get("default_payable_account"))

	if payment_type in ("Receive", "Pay"):
		if not payload.get("paid_from") or not payload.get("paid_to"):
			frappe.throw(
				_(
					"Could not determine paid_from/paid_to for the payment. "
					"Provide the accounts or check the facility account defaults."
				),
				frappe.ValidationError,
			)


def _prepare_purchase_invoice_payload(payload: dict, company: str):
	defaults = get_company_account_defaults(company)
	expense_account = defaults.get("default_expense_account")
	if not expense_account:
		return
	for row in payload.get("items") or []:
		if not row.get("expense_account"):
			row["expense_account"] = expense_account


def _prepare_sales_invoice_payload(payload: dict, company: str):
	"""Default the mandatory per-row account and cost center when the mapper omits them.

	ERPNext backfills these during validate from the Company defaults, but only when the
	Company default fields are set. ``get_company_account_defaults`` also falls back to
	account search, so filling here is strictly more reliable than relying on validate.
	"""
	defaults = get_company_account_defaults(company)
	income_account = defaults.get("default_income_account")
	cost_center = (
		payload.get("cost_center")
		or frappe.db.get_value("Company", company, "cost_center")
		or get_company_root_cost_center(company)
	)
	if cost_center and not payload.get("cost_center"):
		payload["cost_center"] = cost_center
	for row in payload.get("items") or []:
		if income_account and not row.get("income_account"):
			row["income_account"] = income_account
		if cost_center and not row.get("cost_center"):
			row["cost_center"] = cost_center


def _create_document(doctype: str, payload: dict, submit: bool = True, company: str | None = None):
	_validate_doctype(doctype)
	payload = dict(payload or {})
	doctype_payload = dict(payload)
	doctype_payload.pop("submit", None)
	doctype_payload.pop("doctype", None)
	submit = submit and _as_bool(payload.get("submit", 1))

	requested_company = company or doctype_payload.get("company")
	resolved_company = _resolve_company(requested_company)
	_check_facility_doctype(doctype, resolved_company)
	if not _can_write(doctype):
		frappe.throw(
			_("You do not have permission to create {0}.").format(doctype),
			frappe.PermissionError,
		)

	_maybe_ensure_facility_setup(resolved_company)

	integration_id = doctype_payload.get("integration_id")
	if integration_id:
		existing_name = _find_by_integration_id(doctype, integration_id, resolved_company)
		if existing_name:
			doc = frappe.get_doc(doctype, existing_name)
			if submit and doc.meta.is_submittable and doc.docstatus == 0:
				if is_integration_user(frappe.session.user):
					doc.flags.ignore_permissions = True
				doc.submit()
			result = _document_summary(doc)
			result["existed"] = True
			return result

	if doctype == "Item":
		_prepare_item_payload(doctype_payload, resolved_company)
	elif doctype == "Cost Center":
		_prepare_cost_center_payload(doctype_payload, resolved_company)
	elif doctype == "Branch":
		doctype_payload["company"] = resolved_company
	else:
		doctype_payload["company"] = resolved_company
		if doctype == "Payment Entry":
			_prepare_payment_entry_payload(doctype_payload, resolved_company)
		elif doctype == "Purchase Invoice":
			_prepare_purchase_invoice_payload(doctype_payload, resolved_company)
		elif doctype == "Sales Invoice":
			_prepare_sales_invoice_payload(doctype_payload, resolved_company)
		if not doctype_payload.get("naming_series"):
			doctype_payload["naming_series"] = NAMING_SERIES_DEFAULTS[doctype]

	doc = frappe.new_doc(doctype)
	doc.update(doctype_payload)
	integration = is_integration_user(frappe.session.user)
	if integration:
		doc.flags.ignore_permissions = True
	doc.insert(ignore_permissions=integration)

	if submit and doc.meta.is_submittable and doc.docstatus == 0:
		if integration:
			doc.flags.ignore_permissions = True
		doc.submit()

	result = _document_summary(doc)
	result["existed"] = False
	return result


# ---------------------------------------------------------------------------
# Document endpoints
# ---------------------------------------------------------------------------


@frappe.whitelist(methods=["POST"])
def create_document(
	doctype: str,
	data: dict | str | None = None,
	submit: int | bool = 1,
	company: str | None = None,
	**kwargs,
):
	"""Generic idempotent create endpoint for the supported sync DocTypes."""
	payload = _extract_payload(data, kwargs)
	return _create_document(doctype, payload, submit=_as_bool(submit), company=company)


@frappe.whitelist(methods=["POST"])
def create_sales_invoice(
	data: dict | str | None = None, submit: int | bool = 1, company: str | None = None, **kwargs
):
	return _create_document(
		"Sales Invoice", _extract_payload(data, kwargs), submit=_as_bool(submit), company=company
	)


@frappe.whitelist(methods=["POST"])
def create_purchase_invoice(
	data: dict | str | None = None, submit: int | bool = 1, company: str | None = None, **kwargs
):
	return _create_document(
		"Purchase Invoice", _extract_payload(data, kwargs), submit=_as_bool(submit), company=company
	)


@frappe.whitelist(methods=["POST"])
def create_payment_entry(
	data: dict | str | None = None, submit: int | bool = 1, company: str | None = None, **kwargs
):
	return _create_document(
		"Payment Entry", _extract_payload(data, kwargs), submit=_as_bool(submit), company=company
	)


@frappe.whitelist(methods=["POST"])
def create_item(
	data: dict | str | None = None, submit: int | bool = 0, company: str | None = None, **kwargs
):
	return _create_document(
		"Item", _extract_payload(data, kwargs), submit=False, company=company
	)


@frappe.whitelist(methods=["POST"])
def create_cost_center(
	data: dict | str | None = None, submit: int | bool = 0, company: str | None = None, **kwargs
):
	return _create_document(
		"Cost Center", _extract_payload(data, kwargs), submit=False, company=company
	)


@frappe.whitelist(methods=["POST"])
def create_branch(data: dict | str | None = None, company: str | None = None, **kwargs):
	return _create_document(
		"Branch", _extract_payload(data, kwargs), submit=False, company=company
	)


@frappe.whitelist(methods=["POST"])
def upsert_item(data: dict | str | None = None, company: str | None = None, **kwargs):
	return create_item(data=data, company=company, **kwargs)


@frappe.whitelist(methods=["POST"])
def upsert_cost_center(data: dict | str | None = None, company: str | None = None, **kwargs):
	return create_cost_center(data=data, company=company, **kwargs)


@frappe.whitelist(methods=["GET", "POST"])
def find_document(
	doctype: str,
	integration_id: str | None = None,
	name: str | None = None,
	company: str | None = None,
):
	"""Read a supported document by ``name`` or ``integration_id``."""
	_validate_doctype(doctype)
	resolved_company = _resolve_company(company)
	_check_facility_doctype(doctype, resolved_company)
	if not name and integration_id:
		name = _find_by_integration_id(doctype, integration_id, resolved_company)
	if not name or not frappe.db.exists(doctype, name):
		return {"found": False, "document": None}
	if not (is_integration_user(frappe.session.user) or frappe.has_permission(doctype, "read", name)):
		frappe.throw(_("You do not have permission to read {0}.").format(doctype), frappe.PermissionError)
	doc = frappe.get_doc(doctype, name)
	if doctype == "Item":
		if doc.get("restrict_to_companies") and not frappe.db.exists(
			"Company Restriction",
			{
				"parent": doc.name,
				"parenttype": "Item",
				"parentfield": "allowed_companies",
				"company": resolved_company,
			},
		):
			return {"found": False, "document": None}
	elif doc.get("company") and doc.get("company") != resolved_company:
		return {"found": False, "document": None}
	return {"found": True, "document": _document_summary(doc)}


# ---------------------------------------------------------------------------
# Lookup endpoints
# ---------------------------------------------------------------------------


def _party_lookup(doctype: str, display_name: str, company: str):
	from erpnext.healthbuk_erp_setup import find_facility_party

	name = find_facility_party(doctype, display_name, company)
	if not name:
		if not _can_manage_setup():
			return None
		name = (
			get_facility_customer(company)
			if doctype == "Customer"
			else get_facility_supplier(company)
		)
	display_field = "customer_name" if doctype == "Customer" else "supplier_name"
	return {
		"name": name,
		display_field: display_name,
		"doctype": doctype,
		"company": company,
	}


@frappe.whitelist(methods=["GET", "POST"])
def get_logged_in_identity():
	"""Return the logged-in user's name, actual email address and resolved company."""
	user = frappe.session.user
	if not user or user == "Guest":
		frappe.throw(_("Please log in to use the ERP sync API."), frappe.PermissionError)
	email = frappe.db.get_value("User", user, "email") or user
	company = _resolve_company(None)
	return {"user": user, "email": email, "company": company}


@frappe.whitelist(methods=["GET", "POST"])
def lookup_customer(company: str | None = None):
	"""Return the facility's default ``Cash Patient`` Customer."""
	resolved_company = _resolve_company(company)
	_maybe_ensure_facility_setup(resolved_company)
	return _party_lookup("Customer", CASH_PATIENT_NAME, resolved_company)


@frappe.whitelist(methods=["GET", "POST"])
def lookup_supplier(company: str | None = None):
	"""Return the facility's ``HealthBuk Refund Vendor`` Supplier."""
	resolved_company = _resolve_company(company)
	_maybe_ensure_facility_setup(resolved_company)
	return _party_lookup("Supplier", REFUND_VENDOR_NAME, resolved_company)


@frappe.whitelist(methods=["GET", "POST"])
def lookup_mode_of_payment(company: str | None = None, mode_of_payment: str | None = None):
	"""Return shared Modes of Payment with this facility's account rows."""
	resolved_company = _resolve_company(company)
	_maybe_ensure_facility_setup(resolved_company)
	rows = get_facility_mode_accounts(resolved_company)
	if mode_of_payment:
		for row in rows:
			if row["name"] == mode_of_payment:
				return row
		return None
	return rows


@frappe.whitelist(methods=["GET", "POST"])
def get_lookups(company: str | None = None):
	"""Return every master value HealthManager needs to post documents."""
	resolved_company = _resolve_company(company)
	can_manage_setup = _can_manage_setup()
	if can_manage_setup:
		ensure_facility_erp_setup(resolved_company)
		ensure_shared_revenue_items()
		ensure_integration_id_fields()

	customer = _party_lookup("Customer", CASH_PATIENT_NAME, resolved_company)
	supplier = _party_lookup("Supplier", REFUND_VENDOR_NAME, resolved_company)
	modes = get_facility_mode_accounts(resolved_company)
	service_items = get_shared_service_items()
	accounts = get_company_account_defaults(resolved_company)
	items_by_category = {item["category"]: item["name"] for item in service_items}
	return {
		"company": resolved_company,
		"customer": customer,
		"supplier": supplier,
		"cash_patient": customer,
		"refund_vendor": supplier,
		"modes_of_payment": modes,
		"service_items": service_items,
		"revenue_items": [
			item for item in service_items if item["category"] in REVENUE_CATEGORIES
		],
		"expense_items": [
			item for item in service_items if item["category"] in EXPENSE_CATEGORIES
		],
		"items_by_category": items_by_category,
		"refund_item": items_by_category.get("Refund"),
		"default_item_group": PRODUCT_ITEM_GROUP,
		"default_uom": PRODUCT_UOM,
		"default_cost_center": get_company_root_cost_center(resolved_company),
		"default_ledger_cost_center": frappe.db.get_value(
			"Company", resolved_company, "cost_center"
		),
		**accounts,
	}


# ---------------------------------------------------------------------------
# Bill edit / reversal events (HealthManager -> ERP)
# ---------------------------------------------------------------------------

METHOD_LABELS = {
	"pcash": "Cash",
	"card": "Bank",
	"momo": "Mobile Money",
	"cheque": "Cheque",
}


def _event_id(payload: dict) -> str:
	event_id = str(payload.get("event_id") or "").strip()
	if event_id:
		return event_id
	original = str(payload.get("original_uniqueid") or payload.get("integration_id") or "event").strip()
	revision = str(payload.get("revision") or "1").strip()
	event_type = str(payload.get("event_type") or "event").strip()
	return f"{event_type}:{original}:{revision}"


def _event_doc_id(event_id: str, kind: str, suffix: str = "") -> str:
	# Keep deterministic IDs stable across retries and short enough for Data fields.
	base = f"evt:{event_id}:{kind}"
	if suffix:
		base = f"{base}:{suffix}"
	return base[:140]


def _method_map(raw) -> dict[str, float]:
	methods = {"pcash": 0.0, "card": 0.0, "momo": 0.0, "cheque": 0.0}
	if isinstance(raw, str):
		raw = _parse_json_maybe(raw)
	if not isinstance(raw, Mapping):
		return methods
	for key in methods:
		methods[key] = flt(raw.get(key))
	return methods


def _methods_total(methods: Mapping[str, float]) -> float:
	return flt(sum(flt(methods.get(k)) for k in ("pcash", "card", "momo", "cheque")))


def _event_posting_date(payload: dict) -> str:
	for key in ("date", "bill_date", "occurred_at", "edited_at"):
		value = payload.get(key)
		if not value:
			continue
		text = str(value).strip()
		if not text:
			continue
		# Accept YYYY-MM-DD or datetime strings.
		return text[:10]
	return frappe.utils.nowdate()


def _resolve_original_invoice(payload: dict, company: str, is_refund: bool):
	original_id = str(payload.get("original_uniqueid") or payload.get("integration_id") or "").strip()
	if not original_id:
		frappe.throw(_("Bill event is missing original_uniqueid."), frappe.ValidationError)
	doctype = "Purchase Invoice" if is_refund else "Sales Invoice"
	name = _find_by_integration_id(doctype, original_id, company)
	if not name:
		frappe.throw(
			_("{0} for original bill {1} was not found in facility {2}.")
			.format(doctype, original_id, company),
			frappe.DoesNotExistError,
		)
	doc = frappe.get_doc(doctype, name)
	if doc.docstatus != 1:
		frappe.throw(
			_("{0} {1} must be submitted before an edit/reversal can be applied.").format(doctype, name),
			frappe.ValidationError,
		)
	return doc, original_id


def _original_item_row(invoice_doc):
	items = invoice_doc.get("items") or []
	if not items:
		frappe.throw(
			_("Original invoice {0} has no items; cannot create adjustment.").format(invoice_doc.name),
			frappe.ValidationError,
		)
	return items[0]


def _create_adjustment_sales_invoice(original, amount: float, payload: dict, event_id: str, suffix: str):
	"""Create a positive delta Sales Invoice (no cancellation of original)."""
	item = _original_item_row(original)
	payload_date = _event_posting_date(payload)
	doc = frappe.new_doc("Sales Invoice")
	doc.update(
		{
			"company": original.company,
			"customer": original.customer,
			"posting_date": payload_date,
			"due_date": payload_date,
			"set_posting_time": 1,
			"disable_rounded_total": 1,
			"cost_center": original.get("cost_center") or item.get("cost_center"),
			"integration_id": _event_doc_id(event_id, "sales-invoice", suffix),
			"remarks": _("HealthBuk bill edit adjustment for {0} ({1})").format(
				payload.get("original_uniqueid"), event_id
			),
			"currency": original.get("currency"),
			"conversion_rate": original.get("conversion_rate") or 1,
		}
	)
	row = {
		"item_code": item.item_code,
		"qty": 1,
		"rate": flt(amount),
		"uom": item.get("uom") or item.get("stock_uom"),
		"income_account": item.get("income_account"),
		"cost_center": item.get("cost_center") or original.get("cost_center"),
		"description": item.get("description") or _("Bill edit adjustment"),
	}
	doc.append("items", row)
	if is_integration_user(frappe.session.user):
		doc.flags.ignore_permissions = True
	doc.insert(ignore_permissions=is_integration_user(frappe.session.user))
	doc.flags.ignore_permissions = is_integration_user(frappe.session.user)
	doc.submit()
	return doc


def _create_return_sales_invoice(original, amount: float, payload: dict, event_id: str, suffix: str):
	"""Create a Sales Invoice return (credit note) against the original."""
	item = _original_item_row(original)
	payload_date = _event_posting_date(payload)
	doc = frappe.new_doc("Sales Invoice")
	doc.update(
		{
			"company": original.company,
			"customer": original.customer,
			"posting_date": payload_date,
			"due_date": payload_date,
			"set_posting_time": 1,
			"disable_rounded_total": 1,
			"is_return": 1,
			"return_against": original.name,
			"cost_center": original.get("cost_center") or item.get("cost_center"),
			"integration_id": _event_doc_id(event_id, "sales-invoice", suffix),
			"remarks": _("HealthBuk bill reversal/adjustment for {0} ({1})").format(
				payload.get("original_uniqueid"), event_id
			),
			"currency": original.get("currency"),
			"conversion_rate": original.get("conversion_rate") or 1,
			"update_outstanding_for_self": 0,
		}
	)
	row = {
		"item_code": item.item_code,
		"qty": -1,
		"rate": flt(amount),
		"uom": item.get("uom") or item.get("stock_uom"),
		"income_account": item.get("income_account"),
		"cost_center": item.get("cost_center") or original.get("cost_center"),
		"description": item.get("description") or _("Bill reversal adjustment"),
	}
	# link to original row when present for return validation clarity
	if item.get("name"):
		row["sales_invoice_item"] = item.name
	doc.append("items", row)
	if is_integration_user(frappe.session.user):
		doc.flags.ignore_permissions = True
	doc.insert(ignore_permissions=is_integration_user(frappe.session.user))
	doc.flags.ignore_permissions = is_integration_user(frappe.session.user)
	doc.submit()
	return doc


def _create_adjustment_purchase_invoice(original, amount: float, payload: dict, event_id: str, suffix: str):
	item = _original_item_row(original)
	payload_date = _event_posting_date(payload)
	doc = frappe.new_doc("Purchase Invoice")
	doc.update(
		{
			"company": original.company,
			"supplier": original.supplier,
			"posting_date": payload_date,
			"bill_date": payload_date,
			"due_date": payload_date,
			"set_posting_time": 1,
			"disable_rounded_total": 1,
			"cost_center": original.get("cost_center") or item.get("cost_center"),
			"integration_id": _event_doc_id(event_id, "purchase-invoice", suffix),
			"bill_no": _event_doc_id(event_id, "bill", suffix),
			"remarks": _("HealthBuk refund edit adjustment for {0} ({1})").format(
				payload.get("original_uniqueid"), event_id
			),
			"currency": original.get("currency"),
			"conversion_rate": original.get("conversion_rate") or 1,
		}
	)
	row = {
		"item_code": item.item_code,
		"qty": 1,
		"rate": flt(amount),
		"uom": item.get("uom") or item.get("stock_uom"),
		"expense_account": item.get("expense_account"),
		"cost_center": item.get("cost_center") or original.get("cost_center"),
		"description": item.get("description") or _("Refund edit adjustment"),
	}
	doc.append("items", row)
	if is_integration_user(frappe.session.user):
		doc.flags.ignore_permissions = True
	doc.insert(ignore_permissions=is_integration_user(frappe.session.user))
	doc.flags.ignore_permissions = is_integration_user(frappe.session.user)
	doc.submit()
	return doc


def _create_return_purchase_invoice(original, amount: float, payload: dict, event_id: str, suffix: str):
	item = _original_item_row(original)
	payload_date = _event_posting_date(payload)
	doc = frappe.new_doc("Purchase Invoice")
	doc.update(
		{
			"company": original.company,
			"supplier": original.supplier,
			"posting_date": payload_date,
			"bill_date": payload_date,
			"due_date": payload_date,
			"set_posting_time": 1,
			"disable_rounded_total": 1,
			"is_return": 1,
			"return_against": original.name,
			"cost_center": original.get("cost_center") or item.get("cost_center"),
			"integration_id": _event_doc_id(event_id, "purchase-invoice", suffix),
			"bill_no": _event_doc_id(event_id, "bill", suffix),
			"remarks": _("HealthBuk refund reversal/adjustment for {0} ({1})").format(
				payload.get("original_uniqueid"), event_id
			),
			"currency": original.get("currency"),
			"conversion_rate": original.get("conversion_rate") or 1,
			"update_outstanding_for_self": 0,
		}
	)
	row = {
		"item_code": item.item_code,
		"qty": -1,
		"rate": flt(amount),
		"uom": item.get("uom") or item.get("stock_uom"),
		"expense_account": item.get("expense_account"),
		"cost_center": item.get("cost_center") or original.get("cost_center"),
		"description": item.get("description") or _("Refund reversal adjustment"),
	}
	if item.get("name"):
		row["purchase_invoice_item"] = item.name
	doc.append("items", row)
	if is_integration_user(frappe.session.user):
		doc.flags.ignore_permissions = True
	doc.insert(ignore_permissions=is_integration_user(frappe.session.user))
	doc.flags.ignore_permissions = is_integration_user(frappe.session.user)
	doc.submit()
	return doc


def _submit_doc(doc):
	if is_integration_user(frappe.session.user):
		doc.flags.ignore_permissions = True
	if doc.docstatus == 0:
		doc.submit()
	return doc


def _insert_doc(doc):
	if is_integration_user(frappe.session.user):
		doc.flags.ignore_permissions = True
	doc.insert(ignore_permissions=is_integration_user(frappe.session.user))
	return doc


def _create_payment_adjustment(
	*,
	company: str,
	posting_date: str,
	mode_of_payment: str,
	amount: float,
	integration_id: str,
	remarks: str,
	payment_type: str,
	party_type: str,
	party: str,
	reference_doctype: str | None = None,
	reference_name: str | None = None,
	cost_center: str | None = None,
):
	amount = flt(amount)
	if amount <= 0:
		return None, False

	existing_name = _find_by_integration_id("Payment Entry", integration_id, company)
	if existing_name:
		doc = frappe.get_doc("Payment Entry", existing_name)
		if doc.docstatus == 0:
			_submit_doc(doc)
		return doc, True

	payload = {
		"doctype": "Payment Entry",
		"company": company,
		"payment_type": payment_type,
		"party_type": party_type,
		"party": party,
		"mode_of_payment": MODE_LABELS.get(mode_of_payment, mode_of_payment),
		"posting_date": posting_date,
		"reference_date": posting_date,
		"reference_no": reference_name or integration_id,
		"paid_amount": amount,
		"received_amount": amount,
		"integration_id": integration_id,
		"remarks": remarks,
	}
	if cost_center:
		payload["cost_center"] = cost_center
	if reference_doctype and reference_name:
		# Negative outstanding (return/debit/credit note) expects negative allocated amount.
		outstanding = flt(
			frappe.db.get_value(reference_doctype, reference_name, "outstanding_amount"), 2
		)
		allocated = -amount if outstanding < 0 else amount
		payload["references"] = [
			{
				"reference_doctype": reference_doctype,
				"reference_name": reference_name,
				"allocated_amount": allocated,
			}
		]

	# Use the normal creator so account defaults/mode accounts are resolved.
	result = _create_document("Payment Entry", payload, submit=True, company=company)
	doc = frappe.get_doc("Payment Entry", result["name"])
	return doc, bool(result.get("existed"))


def _apply_revenue_event(original_invoice, payload: dict, company: str, event_id: str, *, is_reversal: bool):
	posting_date = _event_posting_date(payload)
	old_methods = _method_map(payload.get("old_methods") or payload.get("posted_methods"))
	new_methods = _method_map(payload.get("new_methods"))
	if is_reversal:
		new_methods = {k: 0.0 for k in old_methods}

	old_total = flt(payload.get("old_total") or payload.get("posted_total") or _methods_total(old_methods))
	new_total = flt(payload.get("new_total") or _methods_total(new_methods))
	delta_total = flt(new_total - old_total)

	created = []
	existed = []

	# Invoice adjustment first so payment references can target it.
	adjust_invoice = None
	return_invoice = None
	if delta_total > 0:
		integration_id = _event_doc_id(event_id, "sales-invoice", "increase")
		existing_name = _find_by_integration_id("Sales Invoice", integration_id, company)
		if existing_name:
			adjust_invoice = frappe.get_doc("Sales Invoice", existing_name)
			existed.append(("Sales Invoice", adjust_invoice.name))
		else:
			adjust_invoice = _create_adjustment_sales_invoice(original_invoice, delta_total, payload, event_id, "increase")
			created.append(("Sales Invoice", adjust_invoice.name))
	elif delta_total < 0:
		integration_id = _event_doc_id(event_id, "sales-invoice", "decrease")
		existing_name = _find_by_integration_id("Sales Invoice", integration_id, company)
		if existing_name:
			return_invoice = frappe.get_doc("Sales Invoice", existing_name)
			existed.append(("Sales Invoice", return_invoice.name))
		else:
			return_invoice = _create_return_sales_invoice(original_invoice, abs(delta_total), payload, event_id, "decrease")
			created.append(("Sales Invoice", return_invoice.name))

	# For full reversal with no delta_total provided but methods present, ensure full return exists.
	if is_reversal and flt(old_total) > 0 and not return_invoice and delta_total == 0:
		integration_id = _event_doc_id(event_id, "sales-invoice", "reversal")
		existing_name = _find_by_integration_id("Sales Invoice", integration_id, company)
		if existing_name:
			return_invoice = frappe.get_doc("Sales Invoice", existing_name)
			existed.append(("Sales Invoice", return_invoice.name))
		else:
			return_invoice = _create_return_sales_invoice(original_invoice, abs(old_total), payload, event_id, "reversal")
			created.append(("Sales Invoice", return_invoice.name))

	party = original_invoice.customer
	remarks_base = _("HealthBuk {0} for {1} ({2})").format(
		"reversal" if is_reversal else "edit", payload.get("original_uniqueid"), event_id
	)

	for method_key in ("pcash", "card", "momo", "cheque"):
		diff = flt(new_methods.get(method_key)) - flt(old_methods.get(method_key))
		if abs(diff) < 0.0001:
			continue
		mode = METHOD_LABELS[method_key]
		if diff > 0:
			ref_doctype = ref_name = None
			if adjust_invoice:
				ref_doctype, ref_name = "Sales Invoice", adjust_invoice.name
			payment, was_existing = _create_payment_adjustment(
				company=company,
				posting_date=posting_date,
				mode_of_payment=mode,
				amount=abs(diff),
				integration_id=_event_doc_id(event_id, "payment", f"{method_key}-receive"),
				remarks=remarks_base,
				payment_type="Receive",
				party_type="Customer",
				party=party,
				reference_doctype=ref_doctype,
				reference_name=ref_name,
				cost_center=original_invoice.get("cost_center"),
			)
		else:
			ref_doctype = ref_name = None
			if return_invoice:
				ref_doctype, ref_name = "Sales Invoice", return_invoice.name
			payment, was_existing = _create_payment_adjustment(
				company=company,
				posting_date=posting_date,
				mode_of_payment=mode,
				amount=abs(diff),
				integration_id=_event_doc_id(event_id, "payment", f"{method_key}-pay"),
				remarks=remarks_base,
				payment_type="Pay",
				party_type="Customer",
				party=party,
				reference_doctype=ref_doctype,
				reference_name=ref_name,
				cost_center=original_invoice.get("cost_center"),
			)
		if payment:
			(created if not was_existing else existed).append(("Payment Entry", payment.name))

	# Full reversal: also ensure any original payment methods with no diff (shouldn't happen) are reversed.
	if is_reversal:
		# When new_methods are zero, diffs already covered all old methods.
		pass

	return {"created": created, "existed": existed, "delta_total": delta_total}


def _apply_refund_event(original_invoice, payload: dict, company: str, event_id: str, *, is_reversal: bool):
	posting_date = _event_posting_date(payload)
	old_methods = _method_map(payload.get("old_methods") or payload.get("posted_methods"))
	new_methods = _method_map(payload.get("new_methods"))
	if is_reversal:
		new_methods = {k: 0.0 for k in old_methods}

	old_total = flt(payload.get("old_total") or payload.get("posted_total") or _methods_total(old_methods))
	new_total = flt(payload.get("new_total") or _methods_total(new_methods))
	delta_total = flt(new_total - old_total)

	created = []
	existed = []

	adjust_invoice = None
	return_invoice = None
	if delta_total > 0:
		integration_id = _event_doc_id(event_id, "purchase-invoice", "increase")
		existing_name = _find_by_integration_id("Purchase Invoice", integration_id, company)
		if existing_name:
			adjust_invoice = frappe.get_doc("Purchase Invoice", existing_name)
			existed.append(("Purchase Invoice", adjust_invoice.name))
		else:
			adjust_invoice = _create_adjustment_purchase_invoice(original_invoice, delta_total, payload, event_id, "increase")
			created.append(("Purchase Invoice", adjust_invoice.name))
	elif delta_total < 0:
		integration_id = _event_doc_id(event_id, "purchase-invoice", "decrease")
		existing_name = _find_by_integration_id("Purchase Invoice", integration_id, company)
		if existing_name:
			return_invoice = frappe.get_doc("Purchase Invoice", existing_name)
			existed.append(("Purchase Invoice", return_invoice.name))
		else:
			return_invoice = _create_return_purchase_invoice(original_invoice, abs(delta_total), payload, event_id, "decrease")
			created.append(("Purchase Invoice", return_invoice.name))

	if is_reversal and flt(old_total) > 0 and not return_invoice and delta_total == 0:
		integration_id = _event_doc_id(event_id, "purchase-invoice", "reversal")
		existing_name = _find_by_integration_id("Purchase Invoice", integration_id, company)
		if existing_name:
			return_invoice = frappe.get_doc("Purchase Invoice", existing_name)
			existed.append(("Purchase Invoice", return_invoice.name))
		else:
			return_invoice = _create_return_purchase_invoice(original_invoice, abs(old_total), payload, event_id, "reversal")
			created.append(("Purchase Invoice", return_invoice.name))

	party = original_invoice.supplier
	remarks_base = _("HealthBuk refund {0} for {1} ({2})").format(
		"reversal" if is_reversal else "edit", payload.get("original_uniqueid"), event_id
	)

	for method_key in ("pcash", "card", "momo", "cheque"):
		diff = flt(new_methods.get(method_key)) - flt(old_methods.get(method_key))
		if abs(diff) < 0.0001:
			continue
		mode = METHOD_LABELS[method_key]
		if diff > 0:
			# More refund paid out to supplier -> Pay supplier.
			ref_doctype = ref_name = None
			if adjust_invoice:
				ref_doctype, ref_name = "Purchase Invoice", adjust_invoice.name
			payment, was_existing = _create_payment_adjustment(
				company=company,
				posting_date=posting_date,
				mode_of_payment=mode,
				amount=abs(diff),
				integration_id=_event_doc_id(event_id, "payment", f"{method_key}-pay"),
				remarks=remarks_base,
				payment_type="Pay",
				party_type="Supplier",
				party=party,
				reference_doctype=ref_doctype,
				reference_name=ref_name,
				cost_center=original_invoice.get("cost_center"),
			)
		else:
			# Refund decreased/reversed -> Receive back from supplier / reverse payment.
			ref_doctype = ref_name = None
			if return_invoice:
				ref_doctype, ref_name = "Purchase Invoice", return_invoice.name
			payment, was_existing = _create_payment_adjustment(
				company=company,
				posting_date=posting_date,
				mode_of_payment=mode,
				amount=abs(diff),
				integration_id=_event_doc_id(event_id, "payment", f"{method_key}-receive"),
				remarks=remarks_base,
				payment_type="Receive",
				party_type="Supplier",
				party=party,
				reference_doctype=ref_doctype,
				reference_name=ref_name,
				cost_center=original_invoice.get("cost_center"),
			)
		if payment:
			(created if not was_existing else existed).append(("Payment Entry", payment.name))

	return {"created": created, "existed": existed, "delta_total": delta_total}


def _apply_bill_event(payload: dict, company: str | None, *, is_reversal: bool):
	payload = dict(payload or {})
	resolved_company = _resolve_company(company)
	_maybe_ensure_facility_setup(resolved_company)
	event_id = _event_id(payload)
	bill_table = str(payload.get("bill_table") or "").strip().lower()
	is_refund = bill_table == "refund"
	doctype = "Purchase Invoice" if is_refund else "Sales Invoice"
	_check_facility_doctype(doctype, resolved_company)
	if not _can_write(doctype) or not _can_write("Payment Entry"):
		frappe.throw(_("You do not have permission to apply HealthBuk bill events."), frappe.PermissionError)

	original_invoice, original_id = _resolve_original_invoice(payload, resolved_company, is_refund)
	if is_refund:
		result = _apply_refund_event(original_invoice, payload, resolved_company, event_id, is_reversal=is_reversal)
	else:
		result = _apply_revenue_event(original_invoice, payload, resolved_company, event_id, is_reversal=is_reversal)

	return {
		"status": "success",
		"event_id": event_id,
		"event_type": "reversal" if is_reversal else "edit",
		"original_uniqueid": original_id,
		"original_invoice": original_invoice.name,
		"company": resolved_company,
		"delta_total": result.get("delta_total"),
		"created": [{"doctype": dt, "name": name} for dt, name in result.get("created", [])],
		"existed": [{"doctype": dt, "name": name} for dt, name in result.get("existed", [])],
		"existed_count": len(result.get("existed", [])),
		"created_count": len(result.get("created", [])),
	}


@frappe.whitelist(methods=["POST"])
def apply_bill_edit(data: dict | str | None = None, company: str | None = None, **kwargs):
	payload = _extract_payload(data, kwargs)
	result = _apply_bill_event(payload, company, is_reversal=False)
	# Compatibility for HealthManager tests/clients expecting existed flag.
	result["existed"] = result.get("existed_count", 0) > 0 and result.get("created_count", 0) == 0
	return result


@frappe.whitelist(methods=["POST"])
def apply_bill_reversal(data: dict | str | None = None, company: str | None = None, **kwargs):
	payload = _extract_payload(data, kwargs)
	result = _apply_bill_event(payload, company, is_reversal=True)
	result["existed"] = result.get("existed_count", 0) > 0 and result.get("created_count", 0) == 0
	return result

