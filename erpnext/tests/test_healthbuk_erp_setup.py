# Copyright (c) 2026, Frappe Technologies Pvt. Ltd. and contributors
# For license information, please see license.txt

import uuid

import frappe
from frappe.tests import IntegrationTestCase

from erpnext.healthbuk_erp_api import (
	create_item,
	find_document,
	get_lookups,
	lookup_customer,
	lookup_mode_of_payment,
	lookup_supplier,
)
from erpnext.healthbuk_erp_setup import (
	CASH_PATIENT_NAME,
	INTEGRATION_FIELDS,
	MODES_OF_PAYMENT,
	PRODUCT_ITEM_GROUP,
	PRODUCT_UOM,
	REFUND_VENDOR_NAME,
	REVENUE_CATEGORIES,
	ensure_erp_integration_setup,
	ensure_facility_erp_setup,
	find_facility_party,
)

ARENA = "Arena Hospital"


class TestHealthBukErpSetup(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		if not frappe.db.exists("Company", ARENA):
			frappe.get_doc(
				{
					"doctype": "Company",
					"company_name": ARENA,
					"abbr": "AH",
					"default_currency": "GHS",
					"country": "Ghana",
					"chart_of_accounts": "Standard",
					"create_chart_of_accounts_based_on": "Standard Template",
					"enabled_modules": [{"module_name": "Accounts"}],
				}
			).insert(ignore_permissions=True)

	def setUp(self):
		ensure_erp_integration_setup()
		ensure_facility_erp_setup(ARENA)

	def test_integration_id_custom_fields_exist(self):
		for doctype in INTEGRATION_FIELDS:
			field = frappe.get_meta(doctype).get_field("integration_id")
			self.assertIsNotNone(field, f"integration_id missing on {doctype}")
			self.assertEqual(field.fieldtype, "Data")
			self.assertEqual(field.label, "Integration ID")

	def test_shared_revenue_item_groups_and_service_items_exist(self):
		self.assertTrue(frappe.db.exists("Item Group", PRODUCT_ITEM_GROUP))
		self.assertTrue(frappe.db.exists("UOM", PRODUCT_UOM))
		for category in REVENUE_CATEGORIES:
			self.assertTrue(frappe.db.exists("Item Group", category), category)
			self.assertTrue(frappe.db.exists("Item", category), category)
			item = frappe.get_doc("Item", category)
			self.assertEqual(item.item_group, category)
			self.assertEqual(item.stock_uom, PRODUCT_UOM)
			self.assertEqual(item.is_stock_item, 0)
			self.assertEqual(item.is_sales_item, 1)
			self.assertEqual(item.is_purchase_item, 1)
			self.assertEqual(item.restrict_to_companies, 0)

	def test_shared_modes_of_payment_have_company_account_rows(self):
		for spec in MODES_OF_PAYMENT:
			mode = spec["mode_of_payment"]
			self.assertTrue(frappe.db.exists("Mode of Payment", mode), mode)
			account = frappe.db.get_value(
				"Mode of Payment Account",
				{"parent": mode, "company": ARENA},
				"default_account",
			)
			self.assertTrue(account, f"{mode} has no account row for {ARENA}")
			self.assertEqual(
				frappe.db.get_value("Account", account, "company"),
				ARENA,
			)

	def test_facility_parties_are_created_and_restricted_to_company(self):
		customer = find_facility_party("Customer", CASH_PATIENT_NAME, ARENA)
		supplier = find_facility_party("Supplier", REFUND_VENDOR_NAME, ARENA)
		self.assertTrue(customer)
		self.assertTrue(supplier)

		customer_doc = frappe.get_doc("Customer", customer)
		self.assertEqual(customer_doc.customer_name, CASH_PATIENT_NAME)
		self.assertEqual(customer_doc.restrict_to_companies, 1)
		self.assertEqual({row.company for row in customer_doc.allowed_companies}, {ARENA})

		supplier_doc = frappe.get_doc("Supplier", supplier)
		self.assertEqual(supplier_doc.supplier_name, REFUND_VENDOR_NAME)
		self.assertEqual(supplier_doc.restrict_to_companies, 1)
		self.assertEqual({row.company for row in supplier_doc.allowed_companies}, {ARENA})

		# Setup is idempotent.
		ensure_facility_erp_setup(ARENA)
		self.assertEqual(find_facility_party("Customer", CASH_PATIENT_NAME, ARENA), customer)
		self.assertEqual(find_facility_party("Supplier", REFUND_VENDOR_NAME, ARENA), supplier)

	def test_lookup_endpoints_return_facility_masters(self):
		customer = lookup_customer(company=ARENA)
		self.assertEqual(customer["customer_name"], CASH_PATIENT_NAME)
		supplier = lookup_supplier(company=ARENA)
		self.assertEqual(supplier["supplier_name"], REFUND_VENDOR_NAME)

		modes = lookup_mode_of_payment(company=ARENA)
		self.assertEqual(
			{mode["name"] for mode in modes},
			{spec["mode_of_payment"] for spec in MODES_OF_PAYMENT},
		)
		for mode in modes:
			self.assertTrue(mode["default_account"])

		lookups = get_lookups(company=ARENA)
		self.assertEqual(lookups["customer"]["name"], customer["name"])
		self.assertEqual(lookups["supplier"]["name"], supplier["name"])
		self.assertEqual({item["name"] for item in lookups["service_items"]}, set(REVENUE_CATEGORIES))
		self.assertEqual(lookups["default_item_group"], PRODUCT_ITEM_GROUP)
		self.assertEqual(lookups["default_uom"], PRODUCT_UOM)

	def test_item_endpoint_is_idempotent_by_integration_id(self):
		suffix = uuid.uuid4().hex[:8]
		integration_id = f"hb-test-product-{suffix}"
		item_group = f"HB Test Group {suffix}"
		uom = f"HB Unit {suffix}"
		payload = {
			"item_code": f"HB-TEST-ITEM-{suffix}",
			"item_name": f"HB Test Item {suffix}",
			"item_group": item_group,
			"stock_uom": uom,
			"integration_id": integration_id,
		}
		first = create_item(data=payload, company=ARENA)
		self.assertFalse(first["existed"])
		self.assertEqual(first["integration_id"], integration_id)
		self.assertTrue(frappe.db.exists("Item Group", item_group))
		self.assertTrue(frappe.db.exists("UOM", uom))

		second = create_item(data=payload, company=ARENA)
		self.assertTrue(second["existed"])
		self.assertEqual(second["name"], first["name"])

		found = find_document(
			"Item", integration_id=integration_id, company=ARENA
		)
		self.assertTrue(found["found"])
		self.assertEqual(found["document"]["name"], first["name"])
