# Copyright (c) 2026, Frappe Technologies Pvt. Ltd. and contributors
# For license information, please see license.txt

import uuid

import frappe
from frappe.utils.password import get_decrypted_password

from erpnext.cashbuk_setup import (
	BILL_TYPE_DOCTYPES,
	BILL_TYPE_FIELD,
	BILL_TYPE_OPTIONS,
	CASH_PATIENT_NAME,
	EXPENSE_CATEGORIES,
	INTEGRATION_FIELDS,
	MODES_OF_PAYMENT,
	PRODUCT_ITEM_GROUP,
	PRODUCT_UOM,
	REFUND_VENDOR_NAME,
	REVENUE_CATEGORIES,
	SERVICE_ITEM_CATEGORIES,
	backfill_bill_types,
	derive_bill_type,
	ensure_company_setup,
	ensure_integration_user,
	ensure_shared_setup,
	find_facility_party,
	get_facility_mode_accounts,
	get_shared_service_items,
	get_site_company,
	service_item_integration_id,
)
from erpnext.healthbuk_erp_api import (
	ALLOWED_DOCTYPES,
	_find_by_integration_id,
	create_branch,
	create_purchase_invoice,
	create_sales_invoice,
	find_document,
	get_lookups,
)
from erpnext.tests.utils import ERPNextTestSuite


class TestCashBukErpSetup(ERPNextTestSuite):
	def setUp(self):
		super().setUp()
		self.company = get_site_company()
		ensure_shared_setup()
		ensure_company_setup(self.company)

	def test_integration_id_custom_fields_exist(self):
		for doctype, spec in INTEGRATION_FIELDS.items():
			field = frappe.get_meta(doctype).get_field("integration_id")
			self.assertIsNotNone(field, f"integration_id missing on {doctype}")
			self.assertEqual(field.fieldtype, "Data")
			self.assertEqual(field.label, "Integration ID")
			self.assertEqual(field.search_index, 1)
			self.assertEqual(field.no_copy, 1)
			if spec.get("allow_on_submit"):
				self.assertEqual(field.allow_on_submit, 1)

	def test_bill_type_custom_fields_exist(self):
		for doctype in BILL_TYPE_DOCTYPES:
			field = frappe.get_meta(doctype).get_field(BILL_TYPE_FIELD)
			self.assertIsNotNone(field, f"{BILL_TYPE_FIELD} missing on {doctype}")
			self.assertEqual(field.fieldtype, "Select")
			self.assertEqual(field.label, "Bill Type")
			self.assertEqual(set(field.options.splitlines()), set(BILL_TYPE_OPTIONS))
			self.assertEqual(field.in_standard_filter, 1)
			self.assertEqual(field.search_index, 1)
			self.assertEqual(field.allow_on_submit, 1)

	def test_bill_type_derived_on_invoice_creation(self):
		credentials = ensure_integration_user(self.company)
		service_items = {row["category"]: row["name"] for row in get_shared_service_items()}
		customer = find_facility_party("Customer", CASH_PATIENT_NAME, self.company)
		supplier = find_facility_party("Supplier", REFUND_VENDOR_NAME, self.company)
		suffix = uuid.uuid4().hex[:8]
		with self.set_user(credentials["user"]):
			sales = create_sales_invoice(
				data={
					"integration_id": f"CASHBUK-SINV-{suffix}",
					"customer": customer,
					"posting_date": frappe.utils.nowdate(),
					"items": [{"item_code": service_items["Lab Bill"], "qty": 1, "rate": 50}],
				}
			)
			purchase = create_purchase_invoice(
				data={
					"integration_id": f"CASHBUK-PINV-{suffix}",
					"supplier": supplier,
					"posting_date": frappe.utils.nowdate(),
					"items": [{"item_code": service_items["Refund"], "qty": 1, "rate": 20}],
				}
			)
			found = find_document(
				doctype="Sales Invoice", integration_id=f"CASHBUK-SINV-{suffix}"
			)
		self.assertEqual(sales["bill_type"], "Lab Bill")
		self.assertEqual(
			frappe.db.get_value("Sales Invoice", sales["name"], BILL_TYPE_FIELD), "Lab Bill"
		)
		self.assertEqual(purchase["bill_type"], "Refund")
		self.assertEqual(
			frappe.db.get_value("Purchase Invoice", purchase["name"], BILL_TYPE_FIELD), "Refund"
		)
		self.assertTrue(found["found"])
		self.assertEqual(found["document"]["bill_type"], "Lab Bill")
		self.assertEqual(
			derive_bill_type(
				[
					{"item_code": service_items["General Bill"]},
					{"item_code": service_items["Medication Bill"]},
				]
			),
			"Mixed",
		)

	def test_backfill_bill_types_on_existing_invoices(self):
		credentials = ensure_integration_user(self.company)
		service_items = {row["category"]: row["name"] for row in get_shared_service_items()}
		customer = find_facility_party("Customer", CASH_PATIENT_NAME, self.company)
		suffix = uuid.uuid4().hex[:8]
		with self.set_user(credentials["user"]):
			sales = create_sales_invoice(
				data={
					"integration_id": f"CASHBUK-SINV-BF-{suffix}",
					"customer": customer,
					"posting_date": frappe.utils.nowdate(),
					"items": [{"item_code": service_items["Deposit"], "qty": 1, "rate": 10}],
				}
			)
		frappe.db.set_value("Sales Invoice", sales["name"], BILL_TYPE_FIELD, None, update_modified=False)
		backfill_bill_types()
		self.assertEqual(
			frappe.db.get_value("Sales Invoice", sales["name"], BILL_TYPE_FIELD), "Deposit"
		)

	def test_bootstrap_is_idempotent(self):
		before = {
			"item_groups": frappe.db.count("Item Group"),
			"items": frappe.db.count("Item"),
			"modes": frappe.db.count("Mode of Payment"),
			"mode_accounts": frappe.db.count("Mode of Payment Account"),
			"customers": frappe.db.count("Customer"),
			"suppliers": frappe.db.count("Supplier"),
		}
		ensure_shared_setup()
		ensure_company_setup(self.company)
		ensure_shared_setup()
		ensure_company_setup(self.company)
		after = {
			"item_groups": frappe.db.count("Item Group"),
			"items": frappe.db.count("Item"),
			"modes": frappe.db.count("Mode of Payment"),
			"mode_accounts": frappe.db.count("Mode of Payment Account"),
			"customers": frappe.db.count("Customer"),
			"suppliers": frappe.db.count("Supplier"),
		}
		self.assertEqual(before, after)

	def test_shared_service_items_and_modes(self):
		service_items = {row["category"]: row for row in get_shared_service_items()}
		self.assertEqual(set(service_items), set(SERVICE_ITEM_CATEGORIES))
		for category, row in service_items.items():
			item = frappe.get_doc("Item", row["name"])
			self.assertEqual(item.integration_id, service_item_integration_id(category))
			self.assertEqual(item.item_group, category)
			self.assertEqual(item.stock_uom, PRODUCT_UOM)
			self.assertEqual(item.is_stock_item, 0)
			self.assertEqual(item.is_purchase_item, 1)
			self.assertEqual(item.is_sales_item, 0 if category in EXPENSE_CATEGORIES else 1)

		modes = {row["name"]: row for row in get_facility_mode_accounts(self.company)}
		self.assertEqual(set(modes), {spec["mode_of_payment"] for spec in MODES_OF_PAYMENT})
		for row in modes.values():
			self.assertTrue(row["default_account"])
			account = frappe.db.get_value(
				"Account", row["default_account"], ["company", "account_type"], as_dict=True
			)
			self.assertEqual(account.company, self.company)
			self.assertIn(account.account_type, ("Bank", "Cash"))

	def test_company_parties_exist(self):
		customer = find_facility_party("Customer", CASH_PATIENT_NAME, self.company)
		supplier = find_facility_party("Supplier", REFUND_VENDOR_NAME, self.company)
		self.assertTrue(customer)
		self.assertTrue(supplier)
		self.assertEqual(frappe.db.get_value("Customer", customer, "customer_name"), CASH_PATIENT_NAME)
		self.assertEqual(frappe.db.get_value("Supplier", supplier, "supplier_name"), REFUND_VENDOR_NAME)

	def test_get_site_company_resolution(self):
		self.assertEqual(get_site_company(), self.company)
		self.assertEqual(get_site_company(self.company), self.company)
		with self.assertRaises(frappe.ValidationError):
			get_site_company(f"Missing Company {uuid.uuid4().hex[:6]}")

	def test_get_lookups_returns_site_company_defaults(self):
		with self.set_user("Administrator"):
			lookups = get_lookups()
		self.assertEqual(lookups["company"], self.company)
		self.assertEqual(lookups["customer"]["customer_name"], CASH_PATIENT_NAME)
		self.assertEqual(lookups["supplier"]["supplier_name"], REFUND_VENDOR_NAME)
		self.assertEqual(lookups["cash_patient"], lookups["customer"])
		self.assertEqual(lookups["refund_vendor"], lookups["supplier"])
		self.assertEqual(lookups["default_item_group"], PRODUCT_ITEM_GROUP)
		self.assertEqual(lookups["default_uom"], PRODUCT_UOM)
		self.assertEqual(
			{item["category"] for item in lookups["service_items"]},
			set(SERVICE_ITEM_CATEGORIES),
		)
		self.assertEqual(
			{item["category"] for item in lookups["revenue_items"]},
			set(REVENUE_CATEGORIES),
		)
		self.assertEqual(
			{item["category"] for item in lookups["expense_items"]},
			set(EXPENSE_CATEGORIES),
		)
		self.assertEqual(len(lookups["modes_of_payment"]), len(MODES_OF_PAYMENT))
		for row in lookups["modes_of_payment"]:
			self.assertTrue(row["default_account"])
		for key in (
			"default_receivable_account",
			"default_payable_account",
			"default_income_account",
			"default_expense_account",
			"default_cash_account",
			"default_bank_account",
		):
			self.assertIn(key, lookups)
		self.assertTrue(lookups["default_cost_center"])

	def test_ensure_integration_user_is_idempotent_and_stores_credentials(self):
		first = ensure_integration_user(self.company)
		second = ensure_integration_user(self.company)
		self.assertEqual(first["user"], second["user"])
		self.assertEqual(first["api_key"], second["api_key"])
		self.assertEqual(first["api_secret"], second["api_secret"])
		self.assertTrue(first["email"].endswith("@cashbuk.com"))
		user_doc = frappe.get_doc("User", first["user"])
		self.assertTrue(user_doc.enabled)
		self.assertEqual(frappe.db.get_value("Company", self.company, "integration_user"), user_doc.name)
		self.assertEqual(
			frappe.db.get_value("Company", self.company, "integration_public_key"),
			first["api_key"],
		)
		self.assertEqual(
			get_decrypted_password(
				"Company", self.company, "integration_secret_key", raise_exception=False
			),
			first["api_secret"],
		)

	def test_create_branch_is_idempotent_for_integration_user(self):
		credentials = ensure_integration_user(self.company)
		suffix = uuid.uuid4().hex[:8]
		payload = {
			"branch": f"CashBuk Branch {suffix}",
			"integration_id": f"CASHBUK-BRANCH-{suffix}",
		}
		with self.set_user(credentials["user"]):
			first = create_branch(data=payload)
			second = create_branch(data=payload)
		self.assertFalse(first["existed"])
		self.assertTrue(second["existed"])
		self.assertEqual(first["name"], second["name"])
		self.assertEqual(first["company"], self.company)
		self.assertEqual(first["integration_id"], payload["integration_id"])

	def test_find_branch_by_integration_id(self):
		credentials = ensure_integration_user(self.company)
		suffix = uuid.uuid4().hex[:8]
		payload = {
			"branch": f"CashBuk Branch {suffix}",
			"integration_id": f"CASHBUK-BRANCH-{suffix}",
		}
		with self.set_user(credentials["user"]):
			created = create_branch(data=payload)
			found = find_document(doctype="Branch", integration_id=payload["integration_id"])
		self.assertTrue(found["found"])
		self.assertEqual(found["document"]["name"], created["name"])
		self.assertEqual(found["document"]["company"], self.company)

	def test_integration_id_lookup_uses_valid_company_fields(self):
		suffix = uuid.uuid4().hex[:8]
		for doctype in ALLOWED_DOCTYPES:
			with self.subTest(doctype=doctype):
				self.assertIsNone(
					_find_by_integration_id(
						doctype, f"CASHBUK-MISSING-{doctype}-{suffix}", self.company
					)
				)
