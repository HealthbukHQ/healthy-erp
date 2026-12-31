# Copyright (c) 2026, Frappe Technologies Pvt. Ltd. and contributors
# For license information, please see license.txt

import uuid

import frappe
from frappe.permissions import add_user_permission
from frappe.utils import flt, getdate, today

from erpnext.healthbuk_erp_api import (
	apply_bill_edit,
	apply_bill_reversal,
	create_branch,
	create_cost_center,
	create_item,
	create_payment_entry,
	create_purchase_invoice,
	create_sales_invoice,
	find_document,
	get_logged_in_identity,
	get_lookups,
	lookup_customer,
	lookup_mode_of_payment,
	lookup_supplier,
)
from erpnext.healthbuk_erp_setup import (
	CASH_PATIENT_NAME,
	EXPENSE_CATEGORIES,
	INTEGRATION_FIELDS,
	MODES_OF_PAYMENT,
	PRODUCT_ITEM_GROUP,
	PRODUCT_UOM,
	REFUND_VENDOR_NAME,
	REVENUE_CATEGORIES,
	SERVICE_ITEM_CATEGORIES,
	_valid_payment_account,
	ensure_facility_erp_setup,
	ensure_integration_id_fields,
	ensure_shared_revenue_items,
	ensure_shared_service_items,
	ensure_uom,
	find_facility_party,
	get_shared_service_items,
	service_item_integration_id,
)
from erpnext.healthbuk_install import FACILITY_USER_ROLE
from erpnext.patches.v17_0 import adopt_legacy_healthbuk_service_items
from erpnext.tests.utils import ERPNextTestSuite

COMPANY = "HB ERP Test Facility"
ABBR = "HBE"


class TestHealthBukErpSetup(ERPNextTestSuite):
	def setUp(self):
		super().setUp()
		self.company = self._create_company(COMPANY, ABBR)
		ensure_integration_id_fields()
		ensure_shared_revenue_items()
		ensure_facility_erp_setup(self.company)
		self._ensure_fiscal_year(self.company)
		self.integration_user = self._make_integration_user(self.company)

	def _create_company(self, name, abbr):
		if frappe.db.exists("Company", name):
			return name
		return frappe.get_doc(
			{
				"doctype": "Company",
				"company_name": name,
				"abbr": abbr,
				"default_currency": "GHS",
				"country": "Ghana",
				"chart_of_accounts": "Standard",
				"create_chart_of_accounts_based_on": "Standard Template",
				"enabled_modules": [{"module_name": "Accounts"}],
			}
		).insert(ignore_permissions=True).name

	def _ensure_fiscal_year(self, company):
		year = str(getdate(today()).year)
		if frappe.db.exists("Fiscal Year", year):
			fy = frappe.get_doc("Fiscal Year", year)
			if not any(row.company == company for row in fy.companies):
				fy.append("companies", {"company": company})
				fy.save(ignore_permissions=True)
			return fy.name
		fy = frappe.get_doc(
			{
				"doctype": "Fiscal Year",
				"year": year,
				"year_start_date": f"{year}-01-01",
				"year_end_date": f"{year}-12-31",
				"companies": [{"company": company}],
			}
		).insert(ignore_permissions=True)
		return fy.name

	def _make_user(self, roles):
		email = f"hb-erp-{uuid.uuid4().hex[:10]}@example.com"
		frappe.get_doc(
			{
				"doctype": "User",
				"email": email,
				"first_name": "HB ERP Test",
				"enabled": 1,
				"send_welcome_email": 0,
				"roles": [{"role": role} for role in roles],
			}
		).insert(ignore_permissions=True)
		return email

	def _make_integration_user(self, company):
		user = self._make_user([FACILITY_USER_ROLE, "Accounts User"])
		add_user_permission("Company", company, user, ignore_permissions=True)
		frappe.db.set_value("Company", company, "integration_user", user, update_modified=False)
		frappe.cache.hdel("user_permissions", user)
		return user

	def _lookups(self):
		return get_lookups(company=self.company)

	def _cost_center(self):
		return frappe.db.get_value("Company", self.company, "cost_center")

	def _set_leaf_group_defaults(self):
		lookups = self._lookups()
		item_code = lookups["items_by_category"]["General Bill"]
		row = {
			"item_code": item_code,
			"qty": 1,
			"rate": 100,
			"uom": lookups["default_uom"],
			"cost_center": lookups["default_ledger_cost_center"],
		}
		if lookups.get("default_income_account"):
			row["income_account"] = lookups["default_income_account"]
		return lookups, row

	def test_integration_id_custom_fields_exist(self):
		for doctype in INTEGRATION_FIELDS:
			field = frappe.get_meta(doctype).get_field("integration_id")
			self.assertIsNotNone(field, f"integration_id missing on {doctype}")
			self.assertEqual(field.fieldtype, "Data")
			self.assertEqual(field.label, "Integration ID")

	def test_shared_revenue_and_refund_items_exist(self):
		self.assertTrue(frappe.db.exists("Item Group", PRODUCT_ITEM_GROUP))
		self.assertTrue(frappe.db.exists("UOM", PRODUCT_UOM))
		service_items = get_shared_service_items()
		for category in SERVICE_ITEM_CATEGORIES:
			self.assertTrue(frappe.db.exists("Item Group", category), category)
			match = next((row for row in service_items if row["category"] == category), None)
			self.assertIsNotNone(match, category)
			doc = frappe.get_doc("Item", match["name"])
			self.assertEqual(doc.item_group, category)
			self.assertEqual(doc.stock_uom, PRODUCT_UOM)
			self.assertEqual(doc.is_stock_item, 0)
			self.assertEqual(doc.is_purchase_item, 1)
			self.assertEqual(doc.restrict_to_companies, 0)
			if category in REVENUE_CATEGORIES:
				self.assertEqual(doc.is_sales_item, 1)
			else:
				self.assertEqual(doc.is_sales_item, 0)

	def test_service_item_does_not_hijack_unrelated_product(self):
		frappe.delete_doc("Item", "Lab Bill", ignore_permissions=True, force=True)
		product = frappe.get_doc(
			{
				"doctype": "Item",
				"item_code": "Lab Bill",
				"item_name": "Lab Bill",
				"item_group": PRODUCT_ITEM_GROUP,
				"stock_uom": PRODUCT_UOM,
				"is_stock_item": 1,
				"restrict_to_companies": 1,
				"allowed_companies": [{"company": self.company}],
			}
		).insert(ignore_permissions=True)
		ensure_shared_service_items()
		product.reload()
		self.assertEqual(product.is_stock_item, 1)
		self.assertEqual(product.item_group, PRODUCT_ITEM_GROUP)
		self.assertEqual(product.restrict_to_companies, 1)
		service = next(
			row for row in get_shared_service_items() if row["category"] == "Lab Bill"
		)
		self.assertTrue(service["name"].startswith("HealthBuk Service - Lab Bill"))
		self.assertNotEqual(service["name"], "Lab Bill")

	def _insert_legacy_service_item(self, category):
		"""An Item as the pre-tag setup created it: no ``integration_id``, group = category."""
		return frappe.get_doc(
			{
				"doctype": "Item",
				"item_code": category,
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
		).insert(ignore_permissions=True)

	def test_patch_adopts_untagged_service_item_without_creating_duplicate(self):
		category = "Debt Recovery"
		tag = service_item_integration_id(category)
		tagged = frappe.db.get_value("Item", {"integration_id": tag}, "name")
		if tagged:
			frappe.delete_doc("Item", tagged, ignore_permissions=True, force=True)
		legacy = self._insert_legacy_service_item(category)

		adopt_legacy_healthbuk_service_items.execute()

		legacy.reload()
		self.assertEqual(legacy.integration_id, tag)
		self.assertFalse(legacy.disabled)
		self.assertEqual(frappe.db.get_value("Item", {"integration_id": tag}, "name"), category)
		self.assertFalse(frappe.db.exists("Item", f"HealthBuk Service - {category}"))

	def test_align_patch_index_drop_does_not_poison_transaction(self):
		from erpnext.patches.v17_0.align_healthbuk_facility_setup import _drop_unique_index

		# On Postgres a failed DDL aborts the whole transaction, so the old
		# MySQL-only ALTER TABLE ... DROP INDEX poisoned every later query in
		# the patch (InFailedSqlTransaction). Both backends must survive this,
		# and the transaction must still be usable afterwards.
		_drop_unique_index("tabDoes Not Exist", "nope")
		self.assertTrue(frappe.db.exists("DocType", "Company"))

	def test_patch_disables_duplicate_untagged_service_item(self):
		category = "Deposit"
		tag = service_item_integration_id(category)
		tagged = frappe.db.get_value("Item", {"integration_id": tag}, "name")
		if tagged:
			frappe.delete_doc("Item", tagged, ignore_permissions=True, force=True)
		legacy = self._insert_legacy_service_item(category)
		# The tagged setup on a site that already had the legacy item creates a new copy.
		ensure_shared_service_items()
		duplicate = frappe.db.get_value("Item", {"integration_id": tag}, "name")
		self.assertNotEqual(duplicate, category)

		adopt_legacy_healthbuk_service_items.execute()

		legacy.reload()
		self.assertFalse(legacy.integration_id)
		self.assertTrue(legacy.disabled)
		self.assertEqual(frappe.db.get_value("Item", {"integration_id": tag}, "name"), duplicate)
		self.assertFalse(frappe.db.get_value("Item", duplicate, "disabled"))

	def test_fractional_uom_is_not_forced_whole_number(self):
		uom = f"kg-{uuid.uuid4().hex[:6]}"
		ensure_uom(uom)
		self.assertEqual(frappe.db.get_value("UOM", uom, "must_be_whole_number"), 0)

	def test_shared_modes_of_payment_have_company_account_rows(self):
		receivable = frappe.db.get_value("Company", self.company, "default_receivable_account")
		if not receivable:
			receivable = frappe.db.get_value(
				"Account",
				{"company": self.company, "is_group": 0, "account_type": "Receivable"},
				"name",
			)
		self.assertIsNone(_valid_payment_account(receivable, self.company))
		for spec in MODES_OF_PAYMENT:
			mode = spec["mode_of_payment"]
			self.assertTrue(frappe.db.exists("Mode of Payment", mode), mode)
			account = frappe.db.get_value(
				"Mode of Payment Account",
				{"parent": mode, "company": self.company},
				"default_account",
			)
			self.assertTrue(account, f"{mode} has no account row for {self.company}")
			row = frappe.db.get_value(
				"Account", account, ["company", "account_type"], as_dict=True
			)
			self.assertEqual(row.company, self.company)
			self.assertIn(row.account_type, ("Bank", "Cash"))

	def test_facility_parties_are_created_and_restricted_to_company(self):
		customer = find_facility_party("Customer", CASH_PATIENT_NAME, self.company)
		supplier = find_facility_party("Supplier", REFUND_VENDOR_NAME, self.company)
		self.assertTrue(customer)
		self.assertTrue(supplier)

		customer_doc = frappe.get_doc("Customer", customer)
		self.assertEqual(customer_doc.customer_name, CASH_PATIENT_NAME)
		self.assertEqual(customer_doc.restrict_to_companies, 1)
		self.assertEqual({row.company for row in customer_doc.allowed_companies}, {self.company})

		supplier_doc = frappe.get_doc("Supplier", supplier)
		self.assertEqual(supplier_doc.supplier_name, REFUND_VENDOR_NAME)
		self.assertEqual(supplier_doc.restrict_to_companies, 1)
		self.assertEqual({row.company for row in supplier_doc.allowed_companies}, {self.company})

		ensure_facility_erp_setup(self.company)
		self.assertEqual(find_facility_party("Customer", CASH_PATIENT_NAME, self.company), customer)
		self.assertEqual(find_facility_party("Supplier", REFUND_VENDOR_NAME, self.company), supplier)

	def test_get_logged_in_identity_returns_user_email_and_company(self):
		user_doc = frappe.get_doc("User", self.integration_user)
		with self.set_user(self.integration_user):
			identity = get_logged_in_identity()
		self.assertEqual(identity["user"], user_doc.name)
		self.assertEqual(identity["email"], user_doc.email)
		self.assertEqual(identity["email"], self.integration_user)
		self.assertEqual(identity["company"], self.company)
		# email_as_user_id_in_tests keeps User.name == User.email in the suite,
		# so the "email differs from name" property only exists in production;
		# assert it only when the environment has distinct values.
		if user_doc.name != user_doc.email:
			self.assertNotEqual(identity["email"], user_doc.name)

	def test_lookup_endpoints_include_accounts_cost_center_parent_and_refund_item(self):
		customer = lookup_customer(company=self.company)
		self.assertEqual(customer["customer_name"], CASH_PATIENT_NAME)
		supplier = lookup_supplier(company=self.company)
		self.assertEqual(supplier["supplier_name"], REFUND_VENDOR_NAME)

		modes = lookup_mode_of_payment(company=self.company)
		self.assertEqual(
			{mode["name"] for mode in modes},
			{spec["mode_of_payment"] for spec in MODES_OF_PAYMENT},
		)
		for mode in modes:
			self.assertTrue(mode["default_account"])

		lookups = get_lookups(company=self.company)
		self.assertEqual(lookups["customer"]["name"], customer["name"])
		self.assertEqual(lookups["supplier"]["name"], supplier["name"])
		self.assertEqual(
			{item["category"] for item in lookups["service_items"]},
			set(SERVICE_ITEM_CATEGORIES),
		)
		self.assertEqual(
			{item["category"] for item in lookups["expense_items"]},
			set(EXPENSE_CATEGORIES),
		)
		self.assertTrue(lookups["refund_item"])
		self.assertEqual(
			frappe.db.get_value("Item", lookups["refund_item"], "is_purchase_item"), 1
		)
		self.assertTrue(frappe.db.get_value("Cost Center", lookups["default_cost_center"], "is_group"))
		for key in (
			"default_receivable_account",
			"default_payable_account",
			"default_income_account",
			"default_expense_account",
			"default_cash_account",
			"default_bank_account",
		):
			self.assertIn(key, lookups)
		self.assertTrue(lookups["default_receivable_account"])
		self.assertTrue(lookups["default_payable_account"])
		self.assertEqual(lookups["default_item_group"], PRODUCT_ITEM_GROUP)
		self.assertEqual(lookups["default_uom"], PRODUCT_UOM)

	def test_lookups_do_not_mutate_for_non_integration_facility_user(self):
		user = self._make_user([FACILITY_USER_ROLE, "Accounts User"])
		add_user_permission("Company", self.company, user, ignore_permissions=True)
		customer = find_facility_party("Customer", CASH_PATIENT_NAME, self.company)
		frappe.delete_doc("Customer", customer, ignore_permissions=True, force=True)
		with self.set_user(user):
			self.assertIsNone(lookup_customer(company=self.company))
		self.assertFalse(find_facility_party("Customer", CASH_PATIENT_NAME, self.company))

	def test_create_branch_is_idempotent_and_company_scoped(self):
		suffix = uuid.uuid4().hex[:8]
		integration_id = f"BRANCH-{suffix}"
		branch_name = f"Branch {suffix}"
		payload = {"branch": branch_name, "integration_id": integration_id}
		with self.set_user(self.integration_user):
			first = create_branch(data=payload)
			second = create_branch(data=payload)
			found = find_document(
				"Branch", integration_id=integration_id, company=self.company
			)

		self.assertFalse(first["existed"])
		self.assertEqual(first["name"], f"{branch_name} - {ABBR}")
		self.assertEqual(first["company"], self.company)
		self.assertEqual(first["integration_id"], integration_id)
		self.assertTrue(frappe.db.exists("Branch", first["name"]))
		self.assertEqual(frappe.db.get_value("Branch", first["name"], "company"), self.company)
		self.assertTrue(second["existed"])
		self.assertEqual(second["name"], first["name"])
		self.assertEqual(second["company"], self.company)
		self.assertTrue(found["found"])
		self.assertEqual(found["document"]["name"], first["name"])

		other_company = self._create_company("HB Branch Test Facility", "HBT")
		other_first = create_branch(data=payload, company=other_company)
		other_second = create_branch(data=payload, company=other_company)
		other_found = find_document(
			"Branch", integration_id=integration_id, company=other_company
		)
		self.assertFalse(other_first["existed"])
		self.assertEqual(other_first["name"], f"{branch_name} - HBT")
		self.assertEqual(other_first["company"], other_company)
		self.assertNotEqual(other_first["name"], first["name"])
		self.assertTrue(other_second["existed"])
		self.assertEqual(other_second["name"], other_first["name"])
		self.assertTrue(other_found["found"])
		self.assertEqual(other_found["document"]["name"], other_first["name"])
		self.assertEqual(
			find_document("Branch", integration_id=integration_id, company=self.company)[
				"document"
			]["name"],
			first["name"],
		)

	def test_create_cost_center_uses_group_parent_and_is_idempotent(self):
		suffix = uuid.uuid4().hex[:8]
		integration_id = f"BR-{suffix}"
		payload = {
			"cost_center_name": f"Branch {suffix}",
			"integration_id": integration_id,
		}
		with self.set_user(self.integration_user):
			first = create_cost_center(data=payload, company=self.company)
			second = create_cost_center(data=payload, company=self.company)

		self.assertFalse(first["existed"])
		self.assertTrue(second["existed"])
		self.assertEqual(second["name"], first["name"])
		doc = frappe.get_doc("Cost Center", first["name"])
		self.assertEqual(doc.is_group, 0)
		self.assertTrue(frappe.db.get_value("Cost Center", doc.parent_cost_center, "is_group"))
		self.assertEqual(doc.company, self.company)

	def test_create_item_is_idempotent_by_integration_id_and_creates_missing_masters(self):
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
		with self.set_user(self.integration_user):
			first = create_item(data=payload, company=self.company)
			second = create_item(data=payload, company=self.company)
			found = find_document("Item", integration_id=integration_id, company=self.company)

		self.assertFalse(first["existed"])
		self.assertTrue(second["existed"])
		self.assertEqual(second["name"], first["name"])
		self.assertTrue(frappe.db.exists("Item Group", item_group))
		uom_row = frappe.db.get_value(
			"UOM", uom, ["must_be_whole_number"], as_dict=True
		)
		self.assertEqual(uom_row.must_be_whole_number, 0)
		item = frappe.get_doc("Item", first["name"])
		self.assertEqual(item.restrict_to_companies, 1)
		self.assertEqual({row.company for row in item.allowed_companies}, {self.company})
		self.assertTrue(found["found"])
		self.assertEqual(found["document"]["name"], first["name"])

	def test_create_sales_invoice_submits_and_duplicate_returns_existed(self):
		lookups, item_row = self._set_leaf_group_defaults()
		suffix = uuid.uuid4().hex[:8]
		payload = {
			"customer": lookups["customer"]["name"],
			"posting_date": today(),
			"due_date": today(),
			"cost_center": lookups["default_ledger_cost_center"],
			"currency": frappe.db.get_value("Company", self.company, "default_currency"),
			"conversion_rate": 1,
			"items": [item_row],
			"integration_id": f"BILL-{suffix}",
		}
		with self.set_user(self.integration_user):
			first = create_sales_invoice(data=payload, company=self.company)
			second = create_sales_invoice(data=payload, company=self.company)
		self.assertFalse(first["existed"])
		self.assertEqual(first["docstatus"], 1)
		self.assertTrue(second["existed"])
		self.assertEqual(second["name"], first["name"])
		self.assertEqual(second["docstatus"], 1)

	def test_sales_invoice_draft_can_be_submitted_later(self):
		lookups, item_row = self._set_leaf_group_defaults()
		suffix = uuid.uuid4().hex[:8]
		payload = {
			"customer": lookups["customer"]["name"],
			"posting_date": today(),
			"due_date": today(),
			"cost_center": lookups["default_ledger_cost_center"],
			"currency": frappe.db.get_value("Company", self.company, "default_currency"),
			"conversion_rate": 1,
			"items": [item_row],
			"integration_id": f"DRAFT-{suffix}",
		}
		with self.set_user(self.integration_user):
			first = create_sales_invoice(data=payload, submit=0, company=self.company)
			second = create_sales_invoice(data=payload, submit=1, company=self.company)
		self.assertFalse(first["existed"])
		self.assertEqual(first["docstatus"], 0)
		self.assertTrue(second["existed"])
		self.assertEqual(second["name"], first["name"])
		self.assertEqual(second["docstatus"], 1)

	def test_create_sales_invoice_defaults_income_account_and_cost_center(self):
		lookups = self._lookups()
		suffix = uuid.uuid4().hex[:8]
		item_row = {
			"item_code": lookups["items_by_category"]["General Bill"],
			"qty": 1,
			"rate": 40,
			"uom": lookups["default_uom"],
		}
		payload = {
			"customer": lookups["customer"]["name"],
			"posting_date": today(),
			"due_date": today(),
			"currency": frappe.db.get_value("Company", self.company, "default_currency"),
			"conversion_rate": 1,
			"items": [item_row],
			"integration_id": f"SI-DEF-{suffix}",
		}
		with self.set_user(self.integration_user):
			result = create_sales_invoice(data=payload, company=self.company)
		self.assertFalse(result["existed"])
		doc = frappe.get_doc("Sales Invoice", result["name"])
		self.assertEqual(doc.docstatus, 1)
		self.assertTrue(doc.cost_center)
		self.assertTrue(doc.items[0].cost_center)
		self.assertTrue(doc.items[0].income_account)
		if lookups.get("default_ledger_cost_center"):
			self.assertEqual(doc.cost_center, lookups["default_ledger_cost_center"])
			self.assertEqual(doc.items[0].cost_center, lookups["default_ledger_cost_center"])
		if lookups.get("default_income_account"):
			self.assertEqual(doc.items[0].income_account, lookups["default_income_account"])

	def test_create_purchase_invoice_uses_refund_item(self):
		lookups = self._lookups()
		suffix = uuid.uuid4().hex[:8]
		item_row = {
			"item_code": lookups["refund_item"],
			"qty": 1,
			"rate": 50,
			"uom": lookups["default_uom"],
			"cost_center": lookups["default_ledger_cost_center"],
		}
		if lookups.get("default_expense_account"):
			item_row["expense_account"] = lookups["default_expense_account"]
		payload = {
			"supplier": lookups["supplier"]["name"],
			"posting_date": today(),
			"bill_date": today(),
			"bill_no": f"REF-{suffix}",
			"cost_center": lookups["default_ledger_cost_center"],
			"currency": frappe.db.get_value("Company", self.company, "default_currency"),
			"conversion_rate": 1,
			"items": [item_row],
			"integration_id": f"REFUND-{suffix}",
		}
		with self.set_user(self.integration_user):
			first = create_purchase_invoice(data=payload, company=self.company)
			second = create_purchase_invoice(data=payload, company=self.company)
		self.assertFalse(first["existed"])
		self.assertEqual(first["docstatus"], 1)
		self.assertTrue(second["existed"])
		self.assertEqual(second["name"], first["name"])

	def test_create_payment_entry_fills_paid_from_and_paid_to(self):
		lookups = self._lookups()
		suffix = uuid.uuid4().hex[:8]
		mode_accounts = {row["name"]: row["default_account"] for row in lookups["modes_of_payment"]}
		receive_payload = {
			"payment_type": "Receive",
			"party_type": "Customer",
			"party": lookups["customer"]["name"],
			"mode_of_payment": "Cash",
			"posting_date": today(),
			"reference_date": today(),
			"reference_no": f"RCV-{suffix}",
			"paid_amount": 100,
			"received_amount": 100,
			"cost_center": lookups["default_ledger_cost_center"],
			"integration_id": f"PAY-R-{suffix}",
		}
		pay_payload = {
			"payment_type": "Pay",
			"party_type": "Supplier",
			"party": lookups["supplier"]["name"],
			"mode_of_payment": "Bank",
			"posting_date": today(),
			"reference_date": today(),
			"reference_no": f"PAY-{suffix}",
			"paid_amount": 50,
			"received_amount": 50,
			"cost_center": lookups["default_ledger_cost_center"],
			"integration_id": f"PAY-P-{suffix}",
		}
		with self.set_user(self.integration_user):
			receive = create_payment_entry(data=receive_payload, submit=0, company=self.company)
			pay = create_payment_entry(data=pay_payload, submit=0, company=self.company)
		receive_doc = frappe.get_doc("Payment Entry", receive["name"])
		pay_doc = frappe.get_doc("Payment Entry", pay["name"])
		self.assertEqual(
			frappe.db.get_value("Account", receive_doc.paid_from, "account_type"),
			"Receivable",
		)
		self.assertEqual(receive_doc.paid_to, mode_accounts["Cash"])
		self.assertEqual(pay_doc.paid_from, mode_accounts["Bank"])
		self.assertEqual(
			frappe.db.get_value("Account", pay_doc.paid_to, "account_type"),
			"Payable",
		)

	def test_create_payment_entry_submit_allocates_against_sales_invoice(self):
		lookups, item_row = self._set_leaf_group_defaults()
		suffix = uuid.uuid4().hex[:8]
		invoice_payload = {
			"customer": lookups["customer"]["name"],
			"posting_date": today(),
			"due_date": today(),
			"cost_center": lookups["default_ledger_cost_center"],
			"currency": frappe.db.get_value("Company", self.company, "default_currency"),
			"conversion_rate": 1,
			"items": [item_row],
			"integration_id": f"BILL-PE-{suffix}",
		}
		payment_payload = {
			"payment_type": "Receive",
			"party_type": "Customer",
			"party": lookups["customer"]["name"],
			"mode_of_payment": "Cash",
			"posting_date": today(),
			"reference_date": today(),
			"reference_no": f"RCV-PE-{suffix}",
			"paid_amount": 100,
			"received_amount": 100,
			"cost_center": lookups["default_ledger_cost_center"],
			"integration_id": f"PAY-PE-{suffix}",
			"references": [
				{
					"reference_doctype": "Sales Invoice",
					"reference_name": "",  # filled in below, after the invoice exists
					"outstanding_amount": 100,
					"allocated_amount": 100,
				}
			],
		}
		with self.set_user(self.integration_user):
			invoice = create_sales_invoice(data=invoice_payload, company=self.company)
			payment_payload["references"][0]["reference_name"] = invoice["name"]
			payment = create_payment_entry(data=payment_payload, company=self.company)

		self.assertEqual(invoice["docstatus"], 1)
		self.assertFalse(payment["existed"])
		self.assertEqual(payment["docstatus"], 1)
		self.assertEqual(
			flt(frappe.db.get_value("Sales Invoice", invoice["name"], "outstanding_amount")), 0
		)
		self.assertTrue(
			frappe.db.exists(
				"GL Entry",
				{"voucher_type": "Payment Entry", "voucher_no": payment["name"], "docstatus": 1},
			)
		)

	def test_cross_facility_access_is_denied(self):
		other_company = self._create_company("HB Other Test Facility", "HOT")
		other_payload = {
			"cost_center_name": f"Other Branch {uuid.uuid4().hex[:6]}",
			"integration_id": f"OTHER-{uuid.uuid4().hex[:6]}",
		}
		other_cc = create_cost_center(data=other_payload, company=other_company)
		with self.set_user(self.integration_user):
			with self.assertRaises(frappe.PermissionError):
				get_lookups(company=other_company)
			with self.assertRaises(frappe.PermissionError):
				create_cost_center(data=other_payload, company=other_company)
			with self.assertRaises(frappe.PermissionError):
				find_document(
					"Cost Center",
					integration_id=other_payload["integration_id"],
					company=other_company,
				)
			result = find_document("Cost Center", name=other_cc["name"], company=self.company)
			self.assertFalse(result["found"])

	def test_integration_id_uniqueness_same_company_and_cross_facility(self):
		suffix = uuid.uuid4().hex[:8]
		integration_id = f"UNIQ-{suffix}"
		payload = {
			"cost_center_name": f"Uniq {suffix}",
			"integration_id": integration_id,
		}
		with self.set_user(self.integration_user):
			first = create_cost_center(data=payload, company=self.company)
		self.assertFalse(first["existed"])

		# Same facility + same integration_id + same doctype is blocked.
		with self.assertRaises(Exception):
			frappe.get_doc(
				{
					"doctype": "Cost Center",
					"cost_center_name": f"Uniq Dup {suffix}",
					"company": self.company,
					"parent_cost_center": get_lookups(company=self.company)["default_cost_center"],
					"is_group": 0,
					"integration_id": integration_id,
				}
			).insert(ignore_permissions=True)

		# Different facility can reuse the same integration_id.
		other_company = self._create_company("HB ERP Uniq Facility", "HBU")
		ensure_facility_erp_setup(other_company)
		other = create_cost_center(data=payload, company=other_company)
		self.assertFalse(other["existed"])
		self.assertNotEqual(other["name"], first["name"])
		self.assertEqual(other["integration_id"], integration_id)

	def _create_posted_sales_invoice(self, amount=100, methods=None):
		lookups, item_row = self._set_leaf_group_defaults()
		item_row = dict(item_row)
		item_row["rate"] = amount
		suffix = uuid.uuid4().hex[:8]
		integration_id = f"BILL-EVT-{suffix}"
		payload = {
			"customer": lookups["customer"]["name"],
			"posting_date": today(),
			"due_date": today(),
			"cost_center": lookups["default_ledger_cost_center"],
			"currency": frappe.db.get_value("Company", self.company, "default_currency"),
			"conversion_rate": 1,
			"items": [item_row],
			"integration_id": integration_id,
		}
		with self.set_user(self.integration_user):
			invoice = create_sales_invoice(data=payload, company=self.company)
		methods = methods or {"pcash": amount}
		for key, value in methods.items():
			if not flt(value):
				continue
			with self.set_user(self.integration_user):
				create_payment_entry(
					data={
						"payment_type": "Receive",
						"party_type": "Customer",
						"party": lookups["customer"]["name"],
						"mode_of_payment": {"pcash": "Cash", "card": "Bank", "momo": "Mobile Money", "cheque": "Cheque"}[key],
						"posting_date": today(),
						"reference_date": today(),
						"reference_no": invoice["name"],
						"paid_amount": value,
						"received_amount": value,
						"cost_center": lookups["default_ledger_cost_center"],
						"integration_id": f"{integration_id}-{key}",
						"references": [
							{
								"reference_doctype": "Sales Invoice",
								"reference_name": invoice["name"],
								"allocated_amount": value,
							}
						],
					},
					company=self.company,
				)
		return integration_id, invoice["name"]

	def _create_posted_refund(self, amount=50):
		lookups = self._lookups()
		suffix = uuid.uuid4().hex[:8]
		integration_id = f"refund:{suffix}"
		item_row = {
			"item_code": lookups["refund_item"],
			"qty": 1,
			"rate": amount,
			"uom": lookups["default_uom"],
			"cost_center": lookups["default_ledger_cost_center"],
		}
		if lookups.get("default_expense_account"):
			item_row["expense_account"] = lookups["default_expense_account"]
		with self.set_user(self.integration_user):
			invoice = create_purchase_invoice(
				data={
					"supplier": lookups["supplier"]["name"],
					"posting_date": today(),
					"bill_date": today(),
					"bill_no": integration_id,
					"cost_center": lookups["default_ledger_cost_center"],
					"currency": frappe.db.get_value("Company", self.company, "default_currency"),
					"conversion_rate": 1,
					"items": [item_row],
					"integration_id": integration_id,
				},
				company=self.company,
			)
			create_payment_entry(
				data={
					"payment_type": "Pay",
					"party_type": "Supplier",
					"party": lookups["supplier"]["name"],
					"mode_of_payment": "Cash",
					"posting_date": today(),
					"reference_date": today(),
					"reference_no": invoice["name"],
					"paid_amount": amount,
					"received_amount": amount,
					"cost_center": lookups["default_ledger_cost_center"],
					"integration_id": f"{integration_id}-pcash",
					"references": [
						{
							"reference_doctype": "Purchase Invoice",
							"reference_name": invoice["name"],
							"allocated_amount": amount,
						}
					],
				},
				company=self.company,
			)
		return integration_id, invoice["name"]

	def test_apply_bill_edit_revenue_increase_and_idempotent(self):
		original_id, original_name = self._create_posted_sales_invoice(amount=100, methods={"pcash": 100})
		payload = {
			"event_id": f"evt-{uuid.uuid4().hex[:10]}",
			"event_type": "edit",
			"bill_table": "generalbills",
			"original_uniqueid": original_id,
			"old_total": 100,
			"new_total": 150,
			"old_methods": {"pcash": 100, "card": 0, "momo": 0, "cheque": 0},
			"new_methods": {"pcash": 150, "card": 0, "momo": 0, "cheque": 0},
			"date": str(today()),
		}
		with self.set_user(self.integration_user):
			first = apply_bill_edit(data=payload, company=self.company)
			second = apply_bill_edit(data=payload, company=self.company)

		self.assertEqual(first["status"], "success")
		self.assertTrue(first["created_count"] >= 1)
		self.assertEqual(second["status"], "success")
		self.assertTrue(second["existed"])
		self.assertEqual(frappe.db.get_value("Sales Invoice", original_name, "docstatus"), 1)
		# original remains unchanged; adjustment docs exist
		adjustments = frappe.get_all(
			"Sales Invoice",
			filters={"company": self.company, "is_return": 0, "integration_id": ["like", f"evt:{payload['event_id']}:sales-invoice%"]},
			pluck="name",
		)
		self.assertEqual(len(adjustments), 1)
		self.assertEqual(flt(frappe.db.get_value("Sales Invoice", adjustments[0], "grand_total")), 50)

	def test_apply_bill_edit_revenue_decrease_and_method_swap(self):
		original_id, original_name = self._create_posted_sales_invoice(
			amount=100, methods={"pcash": 100, "card": 0, "momo": 0, "cheque": 0}
		)
		# decrease total and move remaining to card
		payload = {
			"event_id": f"evt-{uuid.uuid4().hex[:10]}",
			"event_type": "edit",
			"bill_table": "generalbills",
			"original_uniqueid": original_id,
			"old_total": 100,
			"new_total": 80,
			"old_methods": {"pcash": 100, "card": 0, "momo": 0, "cheque": 0},
			"new_methods": {"pcash": 0, "card": 80, "momo": 0, "cheque": 0},
			"date": str(today()),
		}
		with self.set_user(self.integration_user):
			result = apply_bill_edit(data=payload, company=self.company)
		self.assertEqual(result["status"], "success")
		self.assertEqual(frappe.db.get_value("Sales Invoice", original_name, "docstatus"), 1)
		returns = frappe.get_all(
			"Sales Invoice",
			filters={"company": self.company, "is_return": 1, "return_against": original_name, "integration_id": ["like", f"evt:{payload['event_id']}:%"]},
			fields=["name", "grand_total"],
		)
		self.assertEqual(len(returns), 1)
		self.assertEqual(flt(returns[0].grand_total), -20)

	def test_apply_bill_reversal_revenue_full(self):
		original_id, original_name = self._create_posted_sales_invoice(amount=75, methods={"pcash": 75})
		payload = {
			"event_id": f"evt-{uuid.uuid4().hex[:10]}",
			"event_type": "reversal",
			"action": "delete",
			"bill_table": "generalbills",
			"original_uniqueid": original_id,
			"old_total": 75,
			"new_total": 0,
			"old_methods": {"pcash": 75, "card": 0, "momo": 0, "cheque": 0},
			"new_methods": {"pcash": 0, "card": 0, "momo": 0, "cheque": 0},
			"posted_methods": {"pcash": 75, "card": 0, "momo": 0, "cheque": 0},
			"date": str(today()),
		}
		with self.set_user(self.integration_user):
			first = apply_bill_reversal(data=payload, company=self.company)
			second = apply_bill_reversal(data=payload, company=self.company)
		self.assertEqual(first["status"], "success")
		self.assertTrue(second["existed"])
		self.assertEqual(frappe.db.get_value("Sales Invoice", original_name, "docstatus"), 1)
		credit_notes = frappe.get_all(
			"Sales Invoice",
			filters={"company": self.company, "is_return": 1, "return_against": original_name, "integration_id": ["like", f"evt:{payload['event_id']}:%"]},
			pluck="name",
		)
		self.assertEqual(len(credit_notes), 1)
		self.assertEqual(flt(frappe.db.get_value("Sales Invoice", credit_notes[0], "grand_total")), -75)

	def test_apply_bill_edit_and_reversal_refund(self):
		original_id, original_name = self._create_posted_refund(amount=50)
		edit_payload = {
			"event_id": f"evt-{uuid.uuid4().hex[:10]}",
			"event_type": "edit",
			"bill_table": "refund",
			"original_uniqueid": original_id,
			"old_total": 50,
			"new_total": 30,
			"old_methods": {"pcash": 50, "card": 0, "momo": 0, "cheque": 0},
			"new_methods": {"pcash": 30, "card": 0, "momo": 0, "cheque": 0},
			"date": str(today()),
		}
		with self.set_user(self.integration_user):
			edit = apply_bill_edit(data=edit_payload, company=self.company)
		self.assertEqual(edit["status"], "success")
		self.assertEqual(frappe.db.get_value("Purchase Invoice", original_name, "docstatus"), 1)
		debit_notes = frappe.get_all(
			"Purchase Invoice",
			filters={"company": self.company, "is_return": 1, "return_against": original_name},
			pluck="name",
		)
		self.assertTrue(debit_notes)

		rev_payload = {
			"event_id": f"evt-{uuid.uuid4().hex[:10]}",
			"event_type": "reversal",
			"action": "delete",
			"bill_table": "refund",
			"original_uniqueid": original_id,
			"old_total": 30,
			"new_total": 0,
			"old_methods": {"pcash": 30, "card": 0, "momo": 0, "cheque": 0},
			"new_methods": {"pcash": 0, "card": 0, "momo": 0, "cheque": 0},
			"posted_methods": {"pcash": 30, "card": 0, "momo": 0, "cheque": 0},
			"date": str(today()),
		}
		with self.set_user(self.integration_user):
			rev = apply_bill_reversal(data=rev_payload, company=self.company)
		self.assertEqual(rev["status"], "success")
		self.assertEqual(frappe.db.get_value("Purchase Invoice", original_name, "docstatus"), 1)
