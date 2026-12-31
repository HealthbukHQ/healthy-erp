# Copyright (c) 2026, Frappe Technologies Pvt. Ltd. and contributors
# For license information, please see license.txt

import itertools
import json
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import quote

import frappe
from frappe.permissions import add_user_permission

from erpnext.healthbuk_doctype_registry import (
	FACILITY_ADMIN_SETUP_DOCTYPES,
	FACILITY_BUSINESS_DOCTYPES,
	FACILITY_CONTACT_DOCTYPES,
	FACILITY_DIRECT_DOCTYPES,
	FACILITY_LINK_DOCTYPES,
	FACILITY_OPTIONAL_DOCTYPES,
	FACILITY_OWNED_SETUP_DOCTYPES,
	FACILITY_REFERENCE_DOCTYPES,
	FACILITY_RESTRICTED_DOCTYPES,
	FACILITY_SYSTEM_DOCTYPES,
	PLATFORM_ONLY_SETUP_DOCTYPES,
	SHARED_PLATFORM_DOCTYPES,
)
from erpnext.healthbuk_install import (
	FACILITY_ADMIN_ROLE,
	FACILITY_USER_ROLE,
	SUPERADMIN_ROLE,
)
from erpnext.healthbuk_modules import (
	SELECTABLE_MODULES,
	base_module_item_allowed,
	clear_module_cache,
	facility_supports_doctype,
	facility_supports_item,
	get_facility_modules,
	get_owning_modules,
)
from erpnext.healthbuk_tenancy import (
	after_setup_wizard,
	before_request,
	can_manage_facility_modules,
	classify_doctype,
	extend_bootinfo,
	get_allowed_companies,
	get_default_company_for_user,
	get_permission_query_conditions,
	is_platform_admin,
	validate_document_policy,
	_guard_client_method,
	_guard_doctype_request,
	_guard_report_request,
	_is_doc_accessible,
)
from frappe.tests import IntegrationTestCase

ARENA = "Arena Hospital"
PLATFORM = "HealthBuk"


class TestHealthBukDoctypeClassification(IntegrationTestCase):
	def test_every_installed_doctype_is_classified(self):
		installed = frappe.get_all(
			"DocType",
			filters={"istable": 0, "custom": 0},
			pluck="name",
			ignore_permissions=True,
		)
		missing = sorted(name for name in installed if classify_doctype(name) is None)
		self.assertEqual(missing, [], f"Unclassified DocTypes: {missing}")

	def test_registry_sets_are_disjoint(self):
		sets = {
			"direct": FACILITY_DIRECT_DOCTYPES,
			"restricted": FACILITY_RESTRICTED_DOCTYPES,
			"contact": FACILITY_CONTACT_DOCTYPES,
			"system": FACILITY_SYSTEM_DOCTYPES,
			"link": FACILITY_LINK_DOCTYPES,
			"reference": FACILITY_REFERENCE_DOCTYPES,
			"optional": FACILITY_OPTIONAL_DOCTYPES,
			"shared": SHARED_PLATFORM_DOCTYPES,
		}
		for (name_a, set_a), (name_b, set_b) in itertools.combinations(sets.items(), 2):
			overlap = set_a & set_b
			self.assertFalse(overlap, f"{name_a} and {name_b} overlap: {sorted(overlap)}")

	def test_child_tables_inherit_parent_classification(self):
		self.assertEqual(classify_doctype("Facility Module"), "child")
		self.assertEqual(classify_doctype("Sales Invoice Item"), "child")
		self.assertIsNone(classify_doctype("Definitely Not A HealthBuk DocType"))

	def test_stored_print_is_reference_scoped(self):
		# Frappe's print preview stores generated prints with reference_doctype/name.
		self.assertEqual(classify_doctype("Stored Print"), "reference")


class TestHealthBukTenancy(IntegrationTestCase):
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

	def tearDown(self):
		clear_module_cache()
		if hasattr(frappe.local, "healthbuk_cache"):
			frappe.local.healthbuk_cache = {}
		super().tearDown()

	@contextmanager
	def set_user(self, user):
		old_user = frappe.session.user
		try:
			frappe.set_user(user)
			yield
		finally:
			frappe.set_user(old_user)

	def _make_user(self, email, roles, company=None):
		email = email.lower()
		doc = frappe.get_doc(
			{
				"doctype": "User",
				"email": email,
				"first_name": "HealthBuk Test",
				"enabled": 1,
				"send_welcome_email": 0,
				"roles": [{"role": role} for role in roles],
			}
		)
		doc.insert(ignore_permissions=True)
		if company:
			add_user_permission("Company", company, email, ignore_permissions=True)
		frappe.cache.hdel("user_permissions", email)
		frappe.local.cache.clear()
		clear_module_cache()
		return email

	def _set_modules(self, company, modules):
		clear_module_cache()
		cache = frappe.local.healthbuk_cache
		all_companies = frappe.get_all("Company", pluck="name", ignore_permissions=True)
		modules_map = {name: frozenset(get_facility_modules(name)) for name in all_companies}
		modules_map[company] = frozenset(modules)
		cache["modules_map"] = modules_map
		cache[f"modules::{company}"] = frozenset(modules)

	def _facility_account(self, company):
		return frappe.db.get_value(
			"Account",
			{"company": company, "is_group": 0},
			"name",
			order_by="name asc",
		)

	def _facility_mode_account(self, company):
		return frappe.db.get_value(
			"Account",
			{
				"company": company,
				"is_group": 0,
				"account_type": ("in", ["Bank", "Cash", "Receivable"]),
			},
			"name",
			order_by="name asc",
		) or self._facility_account(company)

	def test_facility_user_sees_only_own_facility_and_not_platform(self):
		arena_admin = self._make_user(
			"_hb_arena_admin@example.com",
			[FACILITY_ADMIN_ROLE, FACILITY_USER_ROLE],
			company=ARENA,
		)
		self.assertEqual(get_allowed_companies(arena_admin), {ARENA})

		arena_account = self._facility_account(ARENA)
		platform_account = self._facility_account(PLATFORM)
		platform_account_doc = frappe.get_doc("Account", platform_account)
		arena_account_doc = frappe.get_doc("Account", arena_account)

		with self.set_user(arena_admin):
			companies = frappe.get_list("Company", pluck="name", limit_page_length=0)
			self.assertEqual(set(companies), {ARENA})
			accounts = frappe.get_list("Account", fields=["name", "company"], limit_page_length=0)
			self.assertTrue(accounts)
			self.assertEqual({row.company for row in accounts}, {ARENA})
			self.assertFalse(frappe.has_permission("Account", "read", doc=platform_account_doc))
			self.assertTrue(frappe.has_permission("Account", "read", doc=arena_account_doc))
			with self.assertRaises(frappe.PermissionError):
				frappe.client.get("Account", platform_account)

		superadmin = self._make_user(
			"_hb_cloud_superadmin@example.com",
			[SUPERADMIN_ROLE, "System Manager"],
		)
		self.assertIsNone(get_allowed_companies(superadmin))
		with self.set_user(superadmin):
			companies = frappe.get_list("Account", pluck="company", distinct=True, limit_page_length=0)
			self.assertIn(ARENA, companies)
			self.assertIn(PLATFORM, companies)

	def test_user_without_facility_membership_fails_closed(self):
		no_membership = self._make_user(
			"_hb_no_membership@example.com", [FACILITY_USER_ROLE, "Accounts User"]
		)
		self.assertEqual(get_allowed_companies(no_membership), set())
		arena_account = frappe.get_doc("Account", self._facility_account(ARENA))
		with self.set_user(no_membership):
			self.assertEqual(frappe.get_list("Account", limit_page_length=0), [])
			self.assertEqual(get_permission_query_conditions(no_membership, "Account"), "1=0")
			self.assertFalse(frappe.has_permission("Account", "read", doc=arena_account))
			with self.assertRaises(frappe.PermissionError):
				_guard_doctype_request("read", "Account", arena_account.name)
			with self.assertRaises(frappe.PermissionError):
				frappe.client.get("Account", arena_account.name)

	def test_enabled_modules_apply_d1_module_rule(self):
		arena_admin = self._make_user(
			"_hb_module_admin@example.com",
			[FACILITY_ADMIN_ROLE, FACILITY_USER_ROLE],
			company=ARENA,
		)
		self._set_modules(ARENA, {"Accounts"})
		self.assertTrue(facility_supports_doctype("Account", ARENA))
		self.assertTrue(facility_supports_doctype("Sales Invoice", ARENA))
		self.assertFalse(facility_supports_doctype("Sales Order", ARENA))
		# Accounts still needs these shared masters when Selling/Buying/Stock are off.
		for master in (
			"Buying Settings",
			"Customer",
			"Item",
			"Location",
			"Price List",
			"Projects Settings",
			"Selling Settings",
			"Stock Settings",
			"Supplier",
			"Warehouse",
		):
			self.assertTrue(facility_supports_doctype(master, ARENA), master)

		# Shared Selling + Accounts page stays open while Accounts is enabled.
		self.assertEqual(
			get_owning_modules("page", "point-of-sale"), {"Accounts", "Selling"}
		)
		self.assertTrue(facility_supports_item("page", "point-of-sale", ARENA))

		with self.set_user(arena_admin):
			self.assertEqual(get_permission_query_conditions(arena_admin, "Sales Order"), "1=0")
			self.assertNotEqual(get_permission_query_conditions(arena_admin, "Sales Invoice"), "1=0")
			self.assertNotEqual(get_permission_query_conditions(arena_admin, "Customer"), "1=0")

			# Blocked by list, form, URL and API.
			self.assertEqual(
				frappe.get_all("Sales Order", pluck="name", limit_page_length=1), []
			)
			with self.assertRaises(frappe.PermissionError):
				_guard_doctype_request("read", "Sales Order")
			old_request = getattr(frappe.local, "request", None)
			try:
				frappe.local.request = SimpleNamespace(
					path="/api/v2/document/Sales Order", method="GET"
				)
				with self.assertRaises(frappe.PermissionError):
					before_request()
			finally:
				frappe.local.request = old_request
			_guard_doctype_request("read", "Sales Invoice")
			_guard_doctype_request("read", "Customer")
			# Sales Invoice Item has an accounting-dimension Location link.
			_guard_doctype_request("read", "Location")
			# Purchase Invoice refresh reads Buying Settings even when the
			# Buying module is disabled; shared settings stay read-only.
			_guard_doctype_request("read", "Purchase Invoice")
			_guard_doctype_request("read", "Buying Settings")
			_guard_doctype_request("read", "Selling Settings")
			_guard_doctype_request("read", "Stock Settings")
			_guard_doctype_request("read", "Projects Settings")
			with self.assertRaises(frappe.PermissionError):
				_guard_doctype_request("write", "Buying Settings")

		# Selling only: Sales Order allowed, Accounts-only Account blocked.
		self._set_modules(ARENA, {"Selling"})
		self.assertFalse(facility_supports_doctype("Account", ARENA))
		self.assertTrue(facility_supports_doctype("Sales Order", ARENA))
		self.assertTrue(facility_supports_doctype("Customer", ARENA))
		self.assertTrue(facility_supports_doctype("Item", ARENA))
		self.assertTrue(facility_supports_item("page", "point-of-sale", ARENA))
		with self.set_user(arena_admin):
			with self.assertRaises(frappe.PermissionError):
				_guard_doctype_request("read", "Account")
			_guard_doctype_request("read", "Sales Order")

		# No module: module-owned DocTypes blocked, shared masters stay readable by role.
		self._set_modules(ARENA, set())
		for doctype in ("Account", "Sales Invoice", "Sales Order"):
			self.assertFalse(facility_supports_doctype(doctype, ARENA), doctype)
			with self.set_user(arena_admin):
				self.assertEqual(
					get_permission_query_conditions(arena_admin, doctype), "1=0"
				)
				with self.assertRaises(frappe.PermissionError):
					_guard_doctype_request("read", doctype)
		self.assertFalse(facility_supports_item("page", "point-of-sale", ARENA))
		for master in ("Customer", "Item", "Price List", "Warehouse"):
			self.assertTrue(facility_supports_doctype(master, ARENA), master)
			with self.set_user(arena_admin):
				self.assertNotEqual(
					get_permission_query_conditions(arena_admin, master), "1=0"
				)
				_guard_doctype_request("read", master)

	def test_buying_dashboard_receipt_and_request_doctypes_are_shared_with_stock(self):
		arena_admin = self._make_user(
			"_hb_buying_dash_adm@example.com",
			[FACILITY_ADMIN_ROLE, FACILITY_USER_ROLE],
			company=ARENA,
		)
		self._set_modules(ARENA, {"Buying"})
		for doctype in ("Material Request", "Purchase Receipt"):
			self.assertTrue(facility_supports_doctype(doctype, ARENA), doctype)
			with self.set_user(arena_admin):
				_guard_doctype_request("read", doctype)
		with self.set_user(arena_admin):
			old_form = getattr(frappe.local, "form_dict", None)
			try:
				frappe.local.form_dict = {"report_name": "Purchase Receipt Trends"}
				_guard_report_request(
					"report", "frappe.desk.query_report.run", arena_admin
				)
			finally:
				frappe.local.form_dict = old_form
		# Still blocked when neither Buying nor Stock is enabled.
		self._set_modules(ARENA, {"Accounts"})
		for doctype in ("Material Request", "Purchase Receipt"):
			self.assertFalse(facility_supports_doctype(doctype, ARENA), doctype)

	def test_dashboard_widgets_resolve_with_only_their_module_enabled(self):
		"""Every selectable module's Dashboard widgets must work on their own.

		Catches new module dashboards that reference DocTypes or reports owned
		by another module without declaring the sharing in healthbuk_modules.
		"""
		for module in SELECTABLE_MODULES:
			self._set_modules(ARENA, {module})
			dashboards = frappe.get_all(
				"Dashboard",
				filters={"module": module},
				pluck="name",
				ignore_permissions=True,
			)
			for dashboard_name in dashboards:
				dashboard = frappe.get_doc("Dashboard", dashboard_name)
				for row in dashboard.get("charts") or []:
					chart = frappe.get_doc("Dashboard Chart", row.chart)
					if chart.document_type:
						self.assertTrue(
							facility_supports_doctype(chart.document_type, ARENA),
							f"{module} dashboard {dashboard_name} chart {chart.name} "
							f"uses unsupported DocType {chart.document_type}",
						)
					if chart.report_name:
						self.assertTrue(
							facility_supports_item("report", chart.report_name, ARENA),
							f"{module} dashboard {dashboard_name} chart {chart.name} "
							f"uses unsupported report {chart.report_name}",
						)
						report = frappe.db.get_value(
							"Report",
							chart.report_name,
							["module", "ref_doctype"],
							as_dict=True,
						)
						if report and report.ref_doctype:
							self.assertTrue(
								facility_supports_doctype(report.ref_doctype, ARENA),
								f"{module} dashboard {dashboard_name} chart {chart.name} "
								f"report {chart.report_name} references unsupported "
								f"DocType {report.ref_doctype}",
							)
				for row in dashboard.get("cards") or []:
					card = frappe.get_doc("Number Card", row.card)
					if card.document_type:
						self.assertTrue(
							facility_supports_doctype(card.document_type, ARENA),
							f"{module} dashboard {dashboard_name} card {card.name} "
							f"uses unsupported DocType {card.document_type}",
						)

	def test_nonselectable_modules_blocked_by_url_list_and_api(self):
		arena_admin = self._make_user(
			"_hb_nonselect_adm@example.com",
			[FACILITY_ADMIN_ROLE, FACILITY_USER_ROLE],
			company=ARENA,
		)
		self._set_modules(ARENA, {"Accounts"})
		for doctype in ("Lead", "Issue", "Subcontracting Order"):
			self.assertFalse(facility_supports_doctype(doctype, ARENA), doctype)
			with self.set_user(arena_admin):
				self.assertEqual(
					get_permission_query_conditions(arena_admin, doctype), "1=0"
				)
				with self.assertRaises(frappe.PermissionError):
					_guard_doctype_request("read", doctype)
				old_request = getattr(frappe.local, "request", None)
				try:
					frappe.local.request = SimpleNamespace(
						path=f"/api/v2/document/{doctype}", method="GET"
					)
					with self.assertRaises(frappe.PermissionError):
						before_request()
				finally:
					frappe.local.request = old_request
			with self.set_user(arena_admin):
				old_form = getattr(frappe.local, "form_dict", None)
				try:
					frappe.local.form_dict = {
						"report_name": "Lead Conversion Time"
					}
					self.assertFalse(
						facility_supports_item("report", "Lead Conversion Time", ARENA)
					)
					with self.assertRaises(frappe.PermissionError):
						_guard_report_request(
							"report", "frappe.desk.query_report.run", arena_admin
						)
				finally:
					frappe.local.form_dict = old_form
		# Shared masters needed by a non-selectable module stay readable.
		self.assertTrue(facility_supports_doctype("Supplier", ARENA))
		self.assertTrue(facility_supports_doctype("Item", ARENA))

	def test_base_module_reports_and_pages_blocked_by_url(self):
		arena_admin = self._make_user(
			"_hb_base_report_adm@example.com",
			[FACILITY_ADMIN_ROLE, FACILITY_USER_ROLE],
			company=ARENA,
		)
		self._set_modules(ARENA, {"Accounts"})
		for report in (
			"Audit System Hooks",
			"Database Storage Usage By Tables",
			"Permitted Documents For User",
		):
			self.assertFalse(
				facility_supports_item("report", report, ARENA), report
			)
		self.assertFalse(facility_supports_item("page", "permission-manager", ARENA))
		self.assertTrue(facility_supports_item("page", "dashboard-view", ARENA))
		with self.set_user(arena_admin):
			old_form = getattr(frappe.local, "form_dict", None)
			old_request = getattr(frappe.local, "request", None)
			try:
				frappe.local.form_dict = {"report_name": "Audit System Hooks"}
				with self.assertRaises(frappe.PermissionError):
					_guard_report_request("report", "frappe.desk.query_report.run", arena_admin)
				frappe.local.request = SimpleNamespace(
					path="/api/method/frappe.desk.query_report.run", method="GET"
				)
				with self.assertRaises(frappe.PermissionError):
					before_request()

				frappe.local.form_dict = {"name": "permission-manager"}
				with self.assertRaises(frappe.PermissionError):
					_guard_client_method(
						"frappe.desk.desk_page.getpage", arena_admin, "GET"
					)
				frappe.local.request = SimpleNamespace(
					path="/api/method/frappe.desk.desk_page.getpage", method="GET"
				)
				with self.assertRaises(frappe.PermissionError):
					before_request()
				with self.assertRaises(frappe.PermissionError):
					_guard_doctype_request("read", "Page", "permission-manager")
			finally:
				frappe.local.form_dict = old_form
				frappe.local.request = old_request

	def test_base_ui_pages_and_reports_allowed_by_default_for_facility_admin(self):
		arena_admin = self._make_user(
			"_hb_base_ui_adm@example.com",
			[FACILITY_ADMIN_ROLE, FACILITY_USER_ROLE],
			company=ARENA,
		)
		self._set_modules(ARENA, {"Accounts"})
		# Core pages used by enabled modules (report print preview) are allowed
		# without per-page allow-listing; platform-only pages stay blocked.
		self.assertTrue(base_module_item_allowed("page", "report-print"))
		self.assertTrue(base_module_item_allowed("report", "General Ledger"))
		self.assertFalse(base_module_item_allowed("page", "permission-manager"))
		self.assertFalse(base_module_item_allowed("report", "Audit System Hooks"))
		self.assertTrue(facility_supports_item("page", "report-print", ARENA))
		with self.set_user(arena_admin):
			_guard_doctype_request("read", "Page", "report-print")
			old_form = getattr(frappe.local, "form_dict", None)
			try:
				frappe.local.form_dict = {"report_name": "General Ledger"}
				_guard_report_request("report", "frappe.desk.query_report.run", arena_admin)
			finally:
				frappe.local.form_dict = old_form
			with self.assertRaises(frappe.PermissionError):
				_guard_doctype_request("read", "Page", "permission-manager")
			# Report pages fetch User Settings with the Report name as ``doctype``.
			old_form = getattr(frappe.local, "form_dict", None)
			try:
				frappe.local.form_dict = {"doctype": "General Ledger"}
				_guard_client_method(
					"frappe.model.utils.user_settings.get", arena_admin, "POST"
				)
				_guard_client_method(
					"frappe.model.utils.user_settings.save", arena_admin, "POST"
				)
			finally:
				frappe.local.form_dict = old_form
			# Generic methods may carry non-DocType keys in the doctype argument.
			_guard_doctype_request("read", "General Ledger")
		# A selectable module the facility does not have is still blocked.
		self._set_modules(ARENA, {"Accounts"})
		with self.set_user(arena_admin):
			with self.assertRaises(frappe.PermissionError):
				_guard_doctype_request("read", "Sales Order")

	def test_fiscal_year_scoped_through_companies_child_table(self):
		frappe.db.set_value("Company", PLATFORM, "is_platform_facility", 0)
		clear_module_cache()
		self._set_modules(ARENA, {"Accounts"})
		self._set_modules(PLATFORM, {"Accounts"})
		arena_admin = self._make_user(
			"_hb_fy_arena@example.com",
			[FACILITY_ADMIN_ROLE, FACILITY_USER_ROLE],
			company=ARENA,
		)
		other_admin = self._make_user(
			"_hb_fy_other@example.com",
			[FACILITY_ADMIN_ROLE, FACILITY_USER_ROLE],
			company=PLATFORM,
		)
		with self.set_user(arena_admin):
			arena_fy = frappe.get_doc(
				{
					"doctype": "Fiscal Year",
					"year": "2096",
					"year_start_date": "2096-01-01",
					"year_end_date": "2096-12-31",
					"companies": [{"company": ARENA}],
				}
			).insert()
			self.assertTrue(frappe.has_permission("Fiscal Year", "write", doc=arena_fy))
			self.assertIn(
				arena_fy.name,
				frappe.get_list("Fiscal Year", pluck="name", limit_page_length=0),
			)
		with self.set_user(other_admin):
			other_fy = frappe.get_doc(
				{
					"doctype": "Fiscal Year",
					"year": "2097",
					"year_start_date": "2097-01-01",
					"year_end_date": "2097-12-31",
					"companies": [{"company": PLATFORM}],
				}
			).insert()
			self.assertNotIn(
				arena_fy.name,
				frappe.get_list("Fiscal Year", pluck="name", limit_page_length=0),
			)
			self.assertIn(
				other_fy.name,
				frappe.get_list("Fiscal Year", pluck="name", limit_page_length=0),
			)
			self.assertFalse(frappe.has_permission("Fiscal Year", "write", doc=arena_fy))
		# A record with no company rows is a read-only platform default.
		default_fy = frappe.get_doc(
			{
				"doctype": "Fiscal Year",
				"year": "2095",
				"year_start_date": "2095-01-01",
				"year_end_date": "2095-12-31",
			}
		).insert(ignore_permissions=True)
		with self.set_user(arena_admin):
			self.assertIn(
				default_fy.name,
				frappe.get_list("Fiscal Year", pluck="name", limit_page_length=0),
			)
			self.assertTrue(frappe.has_permission("Fiscal Year", "read", doc=default_fy))
			self.assertFalse(frappe.has_permission("Fiscal Year", "write", doc=default_fy))
			with self.assertRaises(frappe.PermissionError):
				frappe.get_doc("Fiscal Year", default_fy.name).save()

	def test_mode_of_payment_scoped_through_accounts_child_table(self):
		frappe.db.set_value("Company", PLATFORM, "is_platform_facility", 0)
		clear_module_cache()
		self._set_modules(ARENA, {"Accounts"})
		self._set_modules(PLATFORM, {"Accounts"})
		arena_admin = self._make_user(
			"_hb_mop_arena@example.com",
			[FACILITY_ADMIN_ROLE, FACILITY_USER_ROLE],
			company=ARENA,
		)
		other_admin = self._make_user(
			"_hb_mop_other@example.com",
			[FACILITY_ADMIN_ROLE, FACILITY_USER_ROLE],
			company=PLATFORM,
		)
		with self.set_user(arena_admin):
			arena_mop = frappe.get_doc(
				{
					"doctype": "Mode of Payment",
					"mode_of_payment": "_Test Arena Scoped MOP",
					"accounts": [
						{
							"company": ARENA,
							"default_account": self._facility_mode_account(ARENA),
						}
					],
				}
			).insert()
			self.assertIn(
				arena_mop.name,
				frappe.get_list("Mode of Payment", pluck="name", limit_page_length=0),
			)
		with self.set_user(other_admin):
			other_mop = frappe.get_doc(
				{
					"doctype": "Mode of Payment",
					"mode_of_payment": "_Test Other Scoped MOP",
					"accounts": [
						{
							"company": PLATFORM,
							"default_account": self._facility_mode_account(PLATFORM),
						}
					],
				}
			).insert()
			other_list = frappe.get_list(
				"Mode of Payment", pluck="name", limit_page_length=0
			)
			self.assertNotIn(arena_mop.name, other_list)
			self.assertIn(other_mop.name, other_list)
			self.assertFalse(frappe.has_permission("Mode of Payment", "write", doc=arena_mop))
		default_mop = frappe.get_doc(
			{
				"doctype": "Mode of Payment",
				"mode_of_payment": "_Test Platform Default MOP",
			}
		).insert(ignore_permissions=True)
		with self.set_user(arena_admin):
			self.assertIn(
				default_mop.name,
				frappe.get_list("Mode of Payment", pluck="name", limit_page_length=0),
			)
			self.assertTrue(frappe.has_permission("Mode of Payment", "read", doc=default_mop))
			self.assertFalse(frappe.has_permission("Mode of Payment", "write", doc=default_mop))
			self.assertFalse(frappe.has_permission("Mode of Payment", "write", doc=other_mop))

	def test_accounts_module_roles_give_standard_business_permissions(self):
		arena_admin = self._make_user(
			"_hb_accounts_admin@example.com",
			[FACILITY_ADMIN_ROLE, FACILITY_USER_ROLE],
			company=ARENA,
		)
		self._set_modules(ARENA, {"Accounts"})
		with self.set_user(arena_admin):
			for doctype in ("Sales Invoice", "Journal Entry"):
				self.assertTrue(
					frappe.has_permission(doctype, "create"), f"create {doctype}"
				)
				self.assertTrue(
					frappe.has_permission(doctype, "submit"), f"submit {doctype}"
				)
			for doctype in ("Account", "Customer", "Item", "Supplier"):
				self.assertTrue(
					frappe.has_permission(doctype, "read"), f"read {doctype}"
				)
			self.assertEqual(
				get_permission_query_conditions(arena_admin, "Sales Order"), "1=0"
			)

		facility_user = self._make_user(
			"_hb_accounts_user@example.com",
			[FACILITY_USER_ROLE, "Accounts User"],
			company=ARENA,
		)
		with self.set_user(facility_user):
			self.assertTrue(frappe.has_permission("Sales Invoice", "read"))
			self.assertTrue(
				frappe.get_all("Account", pluck="name", limit_page_length=1)
			)

	def test_business_doctypes_have_no_custom_docperm_overrides(self):
		from erpnext.healthbuk_install import ensure_custom_permissions

		ensure_custom_permissions()
		rows = frappe.get_all(
			"Custom DocPerm",
			filters={"parent": ("in", sorted(FACILITY_BUSINESS_DOCTYPES))},
			pluck="parent",
			limit_page_length=0,
			ignore_permissions=True,
		)
		self.assertEqual(sorted(set(rows)), [])
		self.assertTrue(
			frappe.db.exists(
				"Custom DocPerm",
				{"parent": "Fiscal Year", "role": FACILITY_ADMIN_ROLE},
			)
		)

	def test_ensure_custom_permissions_preserves_manual_business_permissions(self):
		from erpnext.healthbuk_install import ensure_custom_permissions

		row = frappe.get_doc(
			{
				"doctype": "Custom DocPerm",
				"parent": "Sales Invoice",
				"parenttype": "DocType",
				"parentfield": "permissions",
				"role": FACILITY_ADMIN_ROLE,
				"permlevel": 0,
				"if_owner": 0,
				"read": 1,
			}
		).insert(ignore_permissions=True)
		ensure_custom_permissions()
		self.assertTrue(frappe.db.exists("Custom DocPerm", row.name))

	def test_platform_only_setup_records_are_read_only_for_facility_admin(self):
		arena_admin = self._make_user(
			"_hb_setup_readonly@example.com",
			[FACILITY_ADMIN_ROLE, FACILITY_USER_ROLE],
			company=ARENA,
		)
		with self.set_user(arena_admin):
			with self.assertRaises(frappe.PermissionError):
				_guard_doctype_request("write", "Accounts Settings")
			with self.assertRaises(frappe.PermissionError):
				_guard_doctype_request("write", "Currency")
			# Read access remains available for form dropdowns/read-only links.
			_guard_doctype_request("read", "Accounts Settings")
			with self.assertRaises(frappe.PermissionError):
				frappe.get_doc("Accounts Settings").save()

	def test_facility_owned_setup_records_are_facility_scoped_and_editable(self):
		arena_admin = self._make_user(
			"_hb_owned_setup@example.com",
			[FACILITY_ADMIN_ROLE, FACILITY_USER_ROLE],
			company=ARENA,
		)
		with self.set_user(arena_admin):
			finance_book = frappe.get_doc(
				{
					"doctype": "Finance Book",
					"finance_book_name": "_Test Arena Finance Book",
				}
			).insert()
			self.assertEqual(finance_book.company, ARENA)
			payment_terms = frappe.get_doc(
				{
					"doctype": "Payment Terms Template",
					"template_name": "_Test Arena Payment Terms",
					"terms": [{"invoice_portion": 100}],
				}
			).insert()
			self.assertEqual(payment_terms.company, ARENA)
			self.assertIn(
				finance_book.name,
				frappe.get_list("Finance Book", pluck="name", limit_page_length=0),
			)
			self.assertIn(
				payment_terms.name,
				frappe.get_list("Payment Terms Template", pluck="name", limit_page_length=0),
			)

		# Another facility cannot see or edit the records.
		frappe.db.set_value("Company", PLATFORM, "is_platform_facility", 0)
		clear_module_cache()
		self._set_modules(PLATFORM, {"Accounts"})
		other_admin = self._make_user(
			"_hb_owned_setup_other@example.com",
			[FACILITY_ADMIN_ROLE, FACILITY_USER_ROLE],
			company=PLATFORM,
		)
		self.assertEqual(get_allowed_companies(other_admin), {PLATFORM})
		with self.set_user(other_admin):
			self.assertNotIn(
				finance_book.name,
				frappe.get_list("Finance Book", pluck="name", limit_page_length=0),
			)
			self.assertNotIn(
				payment_terms.name,
				frappe.get_list(
					"Payment Terms Template", pluck="name", limit_page_length=0
				),
			)
			self.assertFalse(frappe.has_permission("Finance Book", "write", doc=finance_book))
			self.assertFalse(
				frappe.has_permission("Payment Terms Template", "write", doc=payment_terms)
			)

		# Platform-only Setup items remain platform-only.
		for doctype in ("Currency", "Accounts Settings"):
			self.assertIn(doctype, PLATFORM_ONLY_SETUP_DOCTYPES)
		for doctype in ("Finance Book", "Payment Terms Template", "Fiscal Year", "Mode of Payment"):
			self.assertIn(doctype, FACILITY_OWNED_SETUP_DOCTYPES)
		for doctype in ("Fiscal Year", "Mode of Payment"):
			self.assertNotIn(doctype, SHARED_PLATFORM_DOCTYPES)
			self.assertFalse(frappe.get_meta(doctype).get_field("company"))

	def test_facility_cannot_access_another_facility_sales_invoice(self):
		arena_admin = self._make_user(
			"_hb_si_admin@example.com",
			[FACILITY_ADMIN_ROLE, FACILITY_USER_ROLE],
			company=ARENA,
		)
		arena_invoice = frappe._dict(
			doctype="Sales Invoice", name="_Test Arena SI", company=ARENA
		)
		other_invoice = frappe._dict(
			doctype="Sales Invoice", name="_Test Other SI", company=PLATFORM
		)
		from erpnext.healthbuk_tenancy import _has_document_permission

		with self.set_user(arena_admin):
			self.assertTrue(
				_has_document_permission(arena_invoice, "read", arena_admin)
			)
			self.assertFalse(
				_has_document_permission(other_invoice, "read", arena_admin)
			)

	def test_facility_admin_sidebar_allowlist_is_unchanged(self):
		from erpnext.healthbuk_tenancy import FACILITY_ADMIN_SIDEBAR_ALLOW

		self.assertEqual(
			FACILITY_ADMIN_SIDEBAR_ALLOW["Setup"],
			frozenset(
				{
					"Company",
					"User",
					"User Permission",
					"Branch",
					"Department",
					"Designation",
					"Holiday List",
					"Authorization Rule",
					"Email Digest",
					"Email Template",
					"Letter Head",
					"Print Format",
					"Print Heading",
					"Transaction Deletion Record",
					"Call Log",
				}
			),
		)
		self.assertEqual(
			FACILITY_ADMIN_SIDEBAR_ALLOW["Users"], frozenset({"User", "User Permission"})
		)
		self.assertEqual(
			FACILITY_ADMIN_SIDEBAR_ALLOW["Printing"],
			frozenset({"Print Format", "Print Heading", "Letter Head"}),
		)
		self.assertEqual(set(SELECTABLE_MODULES), {
			"Accounts",
			"Buying",
			"Selling",
			"Stock",
			"Manufacturing",
			"Projects",
			"Assets",
			"Quality Management",
		})

	def test_only_superadmin_or_local_system_manager_can_change_modules(self):
		arena_admin = self._make_user(
			"_hb_company_editor@example.com",
			[FACILITY_ADMIN_ROLE, FACILITY_USER_ROLE],
			company=ARENA,
		)
		self.assertFalse(can_manage_facility_modules(arena_admin))
		with self.set_user(arena_admin):
			doc = frappe.get_doc("Company", ARENA)
			doc.set("enabled_modules", [{"module_name": "Selling"}])
			with self.assertRaises(frappe.PermissionError):
				doc.save()

		superadmin = self._make_user(
			"_hb_company_superadmin@example.com",
			[SUPERADMIN_ROLE, "System Manager"],
		)
		self.assertTrue(can_manage_facility_modules(superadmin))
		with self.set_user(superadmin):
			doc = frappe.get_doc("Company", ARENA)
			doc.set("enabled_modules", [{"module_name": "Selling"}])
			doc.save()
		clear_module_cache()
		self.assertEqual(get_facility_modules(ARENA), {"Selling"})

		# Self-hosted local System Manager is the platform admin for its one facility.
		local_admin = self._make_user("_hb_local_admin@example.com", ["System Manager"])
		with patch.dict(frappe.conf, {"healthbuk_deployment_mode": "self_hosted"}):
			self.assertTrue(can_manage_facility_modules(local_admin))
			self.assertTrue(is_platform_admin(local_admin))

		# Facility admins cannot change protected facility identity/platform fields.
		with self.set_user(arena_admin):
			company = frappe.get_doc("Company", ARENA)
			company.load_doc_before_save()
			company.company_name = "Renamed Facility"
			with self.assertRaises(frappe.PermissionError):
				validate_document_policy(company)

	def test_restricted_masters_are_facility_owned_and_shared_ones_read_only(self):
		arena_admin = self._make_user(
			"_hb_pl_admin@example.com",
			[FACILITY_ADMIN_ROLE, FACILITY_USER_ROLE, "Sales Master Manager"],
			company=ARENA,
		)
		with self.set_user(arena_admin):
			doc = frappe.get_doc(
				{
					"doctype": "Price List",
					"price_list_name": "_Test Arena Price List",
					"currency": "GHS",
					"selling": 1,
				}
			).insert()
			self.assertEqual(doc.restrict_to_companies, 1)
			self.assertEqual({row.company for row in doc.allowed_companies}, {ARENA})

			doc.description = "Updated by facility"
			doc.save()
			doc.reload()
			self.assertEqual(doc.description, "Updated by facility")

		# Use the platform facility temporarily as a second tenant to test isolation.
		frappe.db.set_value("Company", PLATFORM, "is_platform_facility", 0)
		clear_module_cache()
		other_admin = self._make_user(
			"_hb_other_tenant@example.com",
			[FACILITY_ADMIN_ROLE, FACILITY_USER_ROLE, "Sales User"],
			company=PLATFORM,
		)
		self.assertEqual(get_allowed_companies(other_admin), {PLATFORM})
		arena_price_list = frappe.get_doc("Price List", "_Test Arena Price List")
		with self.set_user(other_admin):
			self.assertFalse(frappe.has_permission("Price List", "read", doc=arena_price_list))
			self.assertNotIn(
				"_Test Arena Price List",
				frappe.get_list("Price List", pluck="name", limit_page_length=0),
			)
			with self.assertRaises(frappe.PermissionError):
				frappe.client.get("Price List", "_Test Arena Price List")

		superadmin = self._make_user(
			"_hb_pl_superadmin@example.com",
			[SUPERADMIN_ROLE, "System Manager"],
		)
		with self.set_user(superadmin):
			shared = frappe.get_doc(
				{
					"doctype": "Price List",
					"price_list_name": "_Test Shared Price List",
					"currency": "GHS",
					"selling": 1,
				}
			).insert()
			self.assertEqual(shared.restrict_to_companies, 0)

		shared = frappe.get_doc("Price List", "_Test Shared Price List")
		with self.set_user(arena_admin):
			self.assertTrue(frappe.has_permission("Price List", "read", doc=shared))
			self.assertFalse(frappe.has_permission("Price List", "write", doc=shared))
			shared.description = "Facility attempt"
			with self.assertRaises(frappe.PermissionError):
				shared.save()

	def test_facility_user_limit_fields_default_minimum_and_protection(self):
		arena_admin = self._make_user(
			"_hb_limit_fields_admin@example.com",
			[FACILITY_ADMIN_ROLE, FACILITY_USER_ROLE],
			company=ARENA,
		)
		superadmin = self._make_user(
			"_hb_limit_fields_super@example.com",
			[SUPERADMIN_ROLE, "System Manager"],
		)
		defaults = frappe.db.get_value(
			"Company", ARENA, ["enable_user_limit", "max_users"], as_dict=True
		)
		self.assertEqual(int(defaults.get("enable_user_limit") or 0), 0)
		self.assertEqual(int(defaults.get("max_users") or 0), 0)

		with self.set_user(superadmin):
			company = frappe.get_doc("Company", ARENA)
			company.enable_user_limit = 1
			company.max_users = 0
			company.save()
			company.reload()
			self.assertEqual(company.enable_user_limit, 1)
			self.assertEqual(company.max_users, 1)

			company.enable_user_limit = 0
			company.max_users = 5
			company.save()
			company.reload()
			self.assertEqual(company.enable_user_limit, 0)
			self.assertEqual(company.max_users, 0)

			company.enable_user_limit = 1
			company.max_users = 2
			company.save()

		with self.set_user(arena_admin):
			company = frappe.get_doc("Company", ARENA)
			company.enable_user_limit = 0
			company.max_users = 0
			with self.assertRaises(frappe.PermissionError):
				company.save()

	def test_facility_admin_cannot_exceed_facility_user_limit(self):
		arena_admin = self._make_user(
			"_hb_limit_admin@example.com",
			[FACILITY_ADMIN_ROLE, FACILITY_USER_ROLE],
			company=ARENA,
		)
		integration_user = self._make_user(
			"_hb_limit_integration@example.com",
			[FACILITY_USER_ROLE],
			company=ARENA,
		)
		superadmin = self._make_user(
			"_hb_limit_super@example.com",
			[SUPERADMIN_ROLE, "System Manager"],
		)
		frappe.db.set_value(
			"Company",
			ARENA,
			{
				"facility_admin_email": arena_admin,
				"integration_user": integration_user,
				"enable_user_limit": 1,
				"max_users": 1,
			},
		)

		with self.set_user(arena_admin):
			first = frappe.get_doc(
				{
					"doctype": "User",
					"email": "_hb_limit_staff_one@example.com",
					"first_name": "Limit Staff One",
					"send_welcome_email": 0,
					"roles": [{"role": "Accounts User"}],
				}
			).insert()

			with self.assertRaises(frappe.ValidationError):
				frappe.get_doc(
					{
						"doctype": "User",
						"email": "_hb_limit_staff_two@example.com",
						"first_name": "Limit Staff Two",
						"send_welcome_email": 0,
						"roles": [{"role": "Accounts User"}],
					}
				).insert()

			first_doc = frappe.get_doc("User", first.name)
			first_doc.enabled = 0
			first_doc.save()
			second = frappe.get_doc(
				{
					"doctype": "User",
					"email": "_hb_limit_staff_two@example.com",
					"first_name": "Limit Staff Two",
					"send_welcome_email": 0,
					"roles": [{"role": "Accounts User"}],
				}
			).insert()

			first_doc = frappe.get_doc("User", first.name)
			first_doc.enabled = 1
			with self.assertRaises(frappe.ValidationError):
				first_doc.save()

		# The platform superadmin is not bound by the facility admin's user limit.
		with self.set_user(superadmin):
			frappe.get_doc(
				{
					"doctype": "User",
					"email": "_hb_limit_super_created@example.com",
					"first_name": "Limit Super Created",
					"send_welcome_email": 0,
					"roles": [{"role": FACILITY_USER_ROLE}],
				}
			).insert()
		self.assertTrue(frappe.db.exists("User", second.name))

	def test_facility_admin_user_management_scope_and_role_ceiling(self):
		arena_admin = self._make_user(
			"_hb_user_admin@example.com",
			[FACILITY_ADMIN_ROLE, FACILITY_USER_ROLE],
			company=ARENA,
		)
		with self.set_user(arena_admin):
			staff = frappe.get_doc(
				{
					"doctype": "User",
					"email": "_hb_arena_staff@example.com",
					"first_name": "Arena Staff",
					"send_welcome_email": 0,
					"roles": [{"role": "Accounts User"}],
				}
			).insert()
			staff_roles = set(frappe.get_roles(staff.name))
			self.assertTrue({FACILITY_USER_ROLE, "Accounts User"}.issubset(staff_roles))
			self.assertNotIn("System Manager", staff_roles)
			self.assertEqual(
				set(
					frappe.get_all(
						"User Permission",
						filters={"user": staff.name, "allow": "Company"},
						pluck="for_value",
						ignore_permissions=True,
					)
				),
				{ARENA},
			)

			for role in ("System Manager", SUPERADMIN_ROLE):
				bad = frappe.get_doc(
					{
						"doctype": "User",
						"email": f"_hb_bad_{role.lower().replace(' ', '_')}@example.com",
						"first_name": "Bad Role",
						"send_welcome_email": 0,
						"roles": [{"role": role}],
					}
				)
				with self.assertRaises(frappe.PermissionError):
					bad.insert()

			# Cannot escalate an existing staff user either.
			staff_doc = frappe.get_doc("User", staff.name)
			staff_doc.append("roles", {"role": "System Manager"})
			with self.assertRaises(frappe.PermissionError):
				staff_doc.save()

			# Cannot grant a User Permission for another facility.
			bad_permission = frappe.get_doc(
				{
					"doctype": "User Permission",
					"user": staff.name,
					"allow": "Company",
					"for_value": PLATFORM,
				}
			)
			with self.assertRaises(frappe.PermissionError):
				bad_permission.insert()

		# Another facility's user cannot be read or edited by this facility admin.
		other_user = self._make_user(
			"_hb_other_facility_user@example.com",
			[FACILITY_USER_ROLE],
			company=PLATFORM,
		)
		other_user_doc = frappe.get_doc("User", other_user)
		with self.set_user(arena_admin):
			self.assertFalse(frappe.has_permission("User", "write", doc=other_user_doc))
			with self.assertRaises(frappe.PermissionError):
				frappe.get_doc("User", other_user).save()

	def test_setup_wizard_promotes_cloud_operator_but_not_self_hosted(self):
		cloud_user = self._make_user(
			"_hb_wizard_cloud@example.com", ["System Manager"]
		)
		self.assertNotIn(SUPERADMIN_ROLE, frappe.get_roles(cloud_user))
		with patch.dict(frappe.conf, {"healthbuk_deployment_mode": "cloud"}):
			after_setup_wizard({"email": cloud_user})
		roles = set(frappe.get_roles(cloud_user))
		self.assertIn(SUPERADMIN_ROLE, roles)
		self.assertIn("System Manager", roles)

		local_user = self._make_user("_hb_wizard_local@example.com", ["System Manager"])
		with patch.dict(frappe.conf, {"healthbuk_deployment_mode": "self_hosted"}):
			after_setup_wizard({"email": local_user})
		self.assertNotIn(SUPERADMIN_ROLE, frappe.get_roles(local_user))

	def test_request_guards_block_cross_facility_and_disabled_module_access(self):
		arena_admin = self._make_user(
			"_hb_request_admin@example.com",
			[FACILITY_ADMIN_ROLE, FACILITY_USER_ROLE],
			company=ARENA,
		)
		arena_account = self._facility_account(ARENA)
		platform_account = self._facility_account(PLATFORM)
		old_request = getattr(frappe.local, "request", None)
		old_form = getattr(frappe.local, "form_dict", None)
		try:
			with self.set_user(arena_admin):
				frappe.local.form_dict = {"doctype": "Account", "name": platform_account}
				with self.assertRaises(frappe.PermissionError):
					_guard_client_method("frappe.client.get", arena_admin, "GET")
				frappe.local.form_dict = {"doctype": "Account", "name": arena_account}
				_guard_client_method("frappe.client.get", arena_admin, "GET")

				frappe.local.form_dict = {
					"doc": json.dumps({"doctype": "Account", "name": platform_account})
				}
				with self.assertRaises(frappe.PermissionError):
					_guard_client_method("frappe.client.save", arena_admin, "POST")

				frappe.local.form_dict = {}
				frappe.local.request = SimpleNamespace(
					path=f"/api/v2/document/Account/{quote(platform_account)}",
					method="GET",
				)
				with self.assertRaises(frappe.PermissionError):
					before_request()

				frappe.local.request = SimpleNamespace(
					path="/api/v2/document/Sales Order", method="GET"
				)
				with self.assertRaises(frappe.PermissionError):
					before_request()

				frappe.local.request = SimpleNamespace(
					path="/api/v2/document/Account", method="GET"
				)
				before_request()

				frappe.local.request = SimpleNamespace(
					path="/api/v2/document/Company", method="QUERY"
				)
				before_request()

				frappe.local.request = SimpleNamespace(
					path="/api/v2/document/List View Settings", method="QUERY"
				)
				before_request()
		finally:
			frappe.local.request = old_request
			frappe.local.form_dict = old_form

	def test_savedocs_guard_does_not_log_missing_temporary_doc(self):
		arena_admin = self._make_user(
			"_hb_temp_name_admin@example.com",
			[FACILITY_ADMIN_ROLE, FACILITY_USER_ROLE],
			company=ARENA,
		)
		old_form = getattr(frappe.local, "form_dict", None)
		try:
			with self.set_user(arena_admin):
				frappe.local.form_dict = {
					"doc": json.dumps(
						{
							"doctype": "Holiday List",
							"name": "new-holiday-list-test",
							"__islocal": 1,
						}
					)
				}
				frappe.clear_messages()
				_guard_client_method(
					"frappe.desk.form.save.savedocs", arena_admin, "POST"
				)
				self.assertEqual(frappe.local.message_log, [])

				frappe.clear_messages()
				_guard_doctype_request("read", "Account", "missing-account")
				self.assertFalse(_is_doc_accessible("Account", "missing-account", {ARENA}))
				self.assertEqual(frappe.local.message_log, [])
		finally:
			frappe.local.form_dict = old_form
			frappe.clear_messages()

	def test_company_change_on_document_is_blocked(self):
		arena_admin = self._make_user(
			"_hb_move_admin@example.com",
			[FACILITY_ADMIN_ROLE, FACILITY_USER_ROLE],
			company=ARENA,
		)
		arena_account = frappe.get_doc("Account", self._facility_account(ARENA))
		arena_account.load_doc_before_save()
		arena_account.company = PLATFORM
		with self.set_user(arena_admin):
			with self.assertRaises(frappe.PermissionError):
				validate_document_policy(arena_account)

	def test_creating_facility_can_assign_facility_admin(self):
		superadmin = self._make_user(
			"_hb_facility_creator@example.com",
			[SUPERADMIN_ROLE, "System Manager"],
		)
		admin_email = "_hb_first_facility_admin@example.com"
		admin_password = "FacilityAdmin@123"
		with self.set_user(superadmin):
			company = frappe.get_doc(
				{
					"doctype": "Company",
					"company_name": "_Test Admin Facility",
					"abbr": "_TAF",
					"default_currency": "GHS",
					"country": "Ghana",
					"chart_of_accounts": "Standard",
					"create_chart_of_accounts_based_on": "Standard Template",
					"facility_admin_name": "Facility Admin",
					"facility_admin_email": admin_email,
					"facility_admin_password": admin_password,
					"enabled_modules": [{"module_name": "Accounts"}],
				}
			).insert()

		admin = frappe.db.get_value("User", {"email": admin_email}, "name")
		self.assertTrue(admin)
		from frappe.utils.password import check_password

		self.assertTrue(check_password(admin, admin_password))
		self.assertFalse(
			frappe.db.get_value("Company", company.name, "facility_admin_password")
		)
		roles = set(frappe.get_roles(admin))
		self.assertTrue({FACILITY_ADMIN_ROLE, FACILITY_USER_ROLE}.issubset(roles))
		self.assertNotIn("System Manager", roles)
		self.assertNotIn("Administrator", roles)
		self.assertEqual(get_allowed_companies(admin), {company.name})
		self.assertEqual(
			frappe.get_all(
				"User Permission",
				filters={"user": admin, "allow": "Company"},
				pluck="for_value",
				ignore_permissions=True,
			),
			[company.name],
		)
		self.assertEqual(get_default_company_for_user(admin), company.name)

		# The facility admin password can be reset from the facility later.
		new_password = "FacilityAdmin@456"
		with self.set_user(superadmin):
			company_doc = frappe.get_doc("Company", company.name)
			company_doc.facility_admin_password = new_password
			company_doc.save()
		self.assertTrue(check_password(admin, new_password))
		self.assertFalse(
			frappe.db.get_value("Company", company.name, "facility_admin_password")
		)

		with self.set_user(admin):
			self.assertEqual(
				frappe.get_list("Company", pluck="name", limit_page_length=0),
				[company.name],
			)
			self.assertEqual(
				frappe.get_list(
					"Account", pluck="company", distinct=True, limit_page_length=0
				),
				[company.name],
			)
			self.assertTrue(frappe.has_permission("User", "create"))

	def test_reference_doctype_query_conditions_only_use_existing_columns(self):
		arena_admin = self._make_user(
			"_hb_todo_admin@example.com",
			[FACILITY_ADMIN_ROLE, FACILITY_USER_ROLE],
			company=ARENA,
		)
		with self.set_user(arena_admin):
			self.assertEqual(
				frappe.get_list(
					"ToDo",
					fields=["name", "description", "status"],
					filters={"status": "Open"},
					limit_page_length=4,
				),
				[],
			)
			self.assertEqual(frappe.get_list("Notification Log", limit_page_length=1), [])

	def test_organization_setup_is_facility_owned_and_editable(self):
		arena_admin = self._make_user(
			"_hb_org_admin@example.com",
			[FACILITY_ADMIN_ROLE, FACILITY_USER_ROLE],
			company=ARENA,
		)
		other_branch = frappe.get_doc(
			{"doctype": "Branch", "branch": "_Test Other Branch", "company": PLATFORM}
		).insert(ignore_permissions=True)

		with self.set_user(arena_admin):
			branch = frappe.get_doc(
				{"doctype": "Branch", "branch": "_Test Arena Branch"}
			).insert()
			self.assertEqual(branch.company, ARENA)
			designation = frappe.get_doc(
				{"doctype": "Designation", "designation_name": "_Test Arena Nurse"}
			).insert()
			self.assertEqual(designation.company, ARENA)
			holiday_list = frappe.get_doc(
				{
					"doctype": "Holiday List",
					"holiday_list_name": "_Test Arena Holidays",
					"from_date": "2026-01-01",
					"to_date": "2026-12-31",
				}
			).insert()
			self.assertEqual(holiday_list.company, ARENA)
			self.assertEqual(
				frappe.get_list("Branch", pluck="name", limit_page_length=0),
				[branch.name],
			)
			self.assertFalse(frappe.has_permission("Branch", "read", doc=other_branch))
			with self.assertRaises(frappe.PermissionError):
				frappe.get_doc("Branch", other_branch.name).save()
			# Designations were seeded for existing facilities.
			self.assertTrue(
				frappe.db.exists("Designation", {"company": ARENA, "designation_name": "Accountant"})
			)

	def test_facility_templates_can_be_owned_with_platform_defaults_readonly(self):
		arena_admin = self._make_user(
			"_hb_template_admin@example.com",
			[FACILITY_ADMIN_ROLE, FACILITY_USER_ROLE],
			company=ARENA,
		)
		shared = frappe.get_doc(
			{
				"doctype": "Print Heading",
				"print_heading": "_Test Platform Print Heading",
				"company": PLATFORM,
			}
		).insert(ignore_permissions=True)
		self.assertEqual(shared.company, PLATFORM)

		with self.set_user(arena_admin):
			own = frappe.get_doc(
				{"doctype": "Print Heading", "print_heading": "_Test Arena Print Heading"}
			).insert()
			self.assertEqual(own.company, ARENA)
			self.assertTrue(frappe.has_permission("Print Heading", "write", doc=own))
			self.assertFalse(frappe.has_permission("Print Heading", "write", doc=shared))
			with self.assertRaises(frappe.PermissionError):
				shared.save()

	def test_user_owned_shared_preferences_are_writable_by_owning_user(self):
		arena_admin = self._make_user(
			"_hb_dashboard_admin@example.com",
			[FACILITY_ADMIN_ROLE, FACILITY_USER_ROLE],
			company=ARENA,
		)
		with self.set_user(arena_admin):
			doc = frappe.new_doc("Dashboard Settings")
			doc.name = arena_admin
			doc.check_permission("write")
			doc.insert()
			self.assertTrue(frappe.has_permission("Dashboard Settings", "write", doc=doc))
			doc.chart_config = "{}"
			doc.save()
			other_name = frappe.get_all(
				"Dashboard Settings",
				filters={"name": ("!=", arena_admin)},
				pluck="name",
				limit=1,
				ignore_permissions=True,
			)
			if other_name:
				other = frappe.get_doc("Dashboard Settings", other_name[0])
				self.assertFalse(
					frappe.has_permission("Dashboard Settings", "write", doc=other)
				)

	def test_platform_only_records_are_hidden_and_denied(self):
		arena_admin = self._make_user(
			"_hb_system_admin@example.com",
			[FACILITY_ADMIN_ROLE, FACILITY_USER_ROLE],
			company=ARENA,
		)
		with self.set_user(arena_admin):
			self.assertEqual(get_permission_query_conditions(arena_admin, "Activity Log"), "1=0")
			with self.assertRaises(frappe.PermissionError):
				frappe.get_list("Activity Log", limit_page_length=1)
			self.assertFalse(
				frappe.has_permission("Activity Log", "read", doc=frappe.new_doc("Activity Log"))
			)
			with self.assertRaises(frappe.PermissionError):
				_guard_doctype_request("read", "Activity Log")
			# Internal authentication logs are still written by the framework.
			activity = frappe.get_doc(
				{
					"doctype": "Activity Log",
					"user": arena_admin,
					"status": "Success",
					"subject": "_Test login",
					"operation": "Login",
				}
			).insert(ignore_permissions=True, ignore_links=True)
			self.assertTrue(activity.name)

	def test_facility_admin_menu_policy_and_facility_user_landing(self):
		arena_admin = self._make_user(
			"_hb_menu_admin@example.com",
			[FACILITY_ADMIN_ROLE, FACILITY_USER_ROLE],
			company=ARENA,
		)
		facility_user = self._make_user(
			"_hb_menu_user@example.com",
			[FACILITY_USER_ROLE],
			company=ARENA,
		)

		setup_items = [
			{"label": label, "type": "Link", "link_type": "DocType", "link_to": label}
			for label in (
				"Company",
				"Branch",
				"Department",
				"Designation",
				"Holiday List",
				"Authorization Rule",
				"Email Digest",
				"Email Template",
				"Letter Head",
				"Print Format",
				"Print Heading",
				"Transaction Deletion Record",
				"Role",
				"Email Account",
				"System Settings",
				"Global Defaults",
				"Data Import",
				"Call Log",
			)
		]
		new_boot = lambda: {
			"module_sidebars": {
				"Setup": {"name": "Setup", "module": "Setup", "items": list(setup_items)},
				"Users": {
					"name": "Users",
					"module": "Users",
					"items": [
						{"label": "User", "link_type": "DocType", "link_to": "User"},
						{"label": "Role", "link_type": "DocType", "link_to": "Role"},
						{"label": "User Permission", "link_type": "DocType", "link_to": "User Permission"},
					],
				},
				"Printing": {
					"name": "Printing",
					"module": "Printing",
					"items": [
						{"label": "Print Format", "link_type": "DocType", "link_to": "Print Format"},
						{"label": "Print Settings", "link_type": "DocType", "link_to": "Print Settings"},
					],
				},
				"System": {
					"name": "System",
					"module": "System",
					"items": [
						{"label": "System Settings", "link_type": "DocType", "link_to": "System Settings"}
					],
				},
				"Accounts": {
					"name": "Accounts",
					"module": "Accounts",
					"items": [
						{"label": "Account", "link_type": "DocType", "link_to": "Account"}
					],
				},
			},
			"home_shell": "Setup",
		}

		with self.set_user(arena_admin):
			bootinfo = new_boot()
			extend_bootinfo(bootinfo=bootinfo)
			self.assertIn("Setup", bootinfo["module_sidebars"])
			setup_targets = {
				item.get("link_to")
				for item in bootinfo["module_sidebars"]["Setup"]["items"]
			}
			self.assertTrue(
				{
					"Company",
					"Branch",
					"Department",
					"Designation",
					"Holiday List",
					"Authorization Rule",
					"Email Digest",
					"Email Template",
					"Letter Head",
					"Print Format",
					"Print Heading",
					"Transaction Deletion Record",
				}.issubset(setup_targets)
			)
			self.assertFalse(
				{
					"Role",
					"Email Account",
					"System Settings",
					"Global Defaults",
					"Data Import",
					"Call Log",
				}.intersection(setup_targets)
			)
			self.assertEqual(
				{item.get("link_to") for item in bootinfo["module_sidebars"]["Users"]["items"]},
				{"User", "User Permission"},
			)
			self.assertEqual(
				{item.get("link_to") for item in bootinfo["module_sidebars"]["Printing"]["items"]},
				{"Print Format"},
			)
			self.assertNotIn("System", bootinfo["module_sidebars"])

		with self.set_user(facility_user):
			bootinfo = new_boot()
			extend_bootinfo(bootinfo=bootinfo)
			self.assertEqual(set(bootinfo["module_sidebars"]), {"Accounts"})
			self.assertEqual(bootinfo["home_shell"], "Accounts")

	def test_bootinfo_filters_hidden_companies_and_disabled_modules(self):
		arena_admin = self._make_user(
			"_hb_boot_admin@example.com",
			[FACILITY_ADMIN_ROLE, FACILITY_USER_ROLE],
			company=ARENA,
		)
		bootinfo = {
			"docs": [
				{"doctype": ":Company", "name": PLATFORM},
				{"doctype": ":Company", "name": ARENA},
			],
			"sysdefaults": {"company": ARENA},
			"module_sidebars": {
				"Accounts": {
					"name": "Accounts",
					"module": "Accounts",
					"items": [
						{"link_type": "DocType", "link_to": "Account"},
						{"link_type": "DocType", "link_to": "Sales Order"},
					],
				},
				"Selling": {
					"name": "Selling",
					"module": "Selling",
					"items": [{"link_type": "DocType", "link_to": "Sales Order"}],
				},
			},
			"entity_module": {"Account": "Accounts", "Sales Order": "Selling"},
			"workspaces": {
				"pages": [
					{"name": "Accounting", "module": "Accounts", "link_type": "DocType", "link_to": None},
					{"name": "Selling", "module": "Selling", "link_type": "DocType", "link_to": None},
				]
			},
			"dashboards": [{"name": "Accounts", "module": "Accounts"}, {"name": "Selling", "module": "Selling"}],
			"module_app": {"Accounts": "erpnext", "Selling": "erpnext"},
			"allowed_reports": {},
			"page_info": {},
			"dock": {},
			"app_data": [],
			"home_shell": "Selling",
		}
		with self.set_user(arena_admin):
			extend_bootinfo(bootinfo=bootinfo)
		self.assertFalse(bootinfo["healthbuk_can_manage_modules"])
		self.assertEqual(
			{row["name"] for row in bootinfo["docs"] if row["doctype"] == ":Company"},
			{ARENA},
		)
		self.assertNotIn("Selling", bootinfo["module_sidebars"])
		self.assertNotIn("Sales Order", bootinfo["entity_module"])
		self.assertEqual(
			[page["name"] for page in bootinfo["workspaces"]["pages"]], ["Accounting"]
		)
		self.assertEqual([d["name"] for d in bootinfo["dashboards"]], ["Accounts"])
		self.assertEqual(bootinfo["home_shell"], "Accounts")
		self.assertNotIn("Selling", bootinfo["module_app"])

	def test_facility_boot_dashboard_route_is_their_nearest_dashboard(self):
		arena_admin = self._make_user(
			"_hb_dashboard_route_admin@example.com",
			[FACILITY_ADMIN_ROLE, FACILITY_USER_ROLE],
			company=ARENA,
		)
		facility_user = self._make_user(
			"_hb_dashboard_route_user@example.com",
			[FACILITY_USER_ROLE],
			company=ARENA,
		)
		superadmin = self._make_user(
			"_hb_dashboard_route_super@example.com",
			[SUPERADMIN_ROLE, "System Manager"],
		)
		self._set_modules(ARENA, {"Accounts"})

		new_boot = lambda: {
			"user": {},
			"module_sidebars": {
				"Accounts": {
					"name": "Accounts",
					"module": "Accounts",
					"items": [
						{
							"type": "Link",
							"label": "Home",
							"link_type": "Workspace",
							"link_to": "Accounting",
						},
						{"type": "Link", "label": "Account", "link_type": "DocType", "link_to": "Account"},
					],
					"workspaces": ["Invoicing", "Accounting"],
				}
			},
			"workspaces": {
				"pages": [
					{"name": "Invoicing", "module": "Accounts", "title": "Invoicing", "public": 1},
					{"name": "Accounting", "module": "Accounts", "title": "Accounting", "public": 1},
				]
			},
			"home_shell": "Accounts",
		}

		with self.set_user(arena_admin):
			bootinfo = new_boot()
			extend_bootinfo(bootinfo=bootinfo)
			self.assertTrue(bootinfo["healthbuk_is_facility_user"])
			self.assertEqual(bootinfo["healthbuk_dashboard_route"], "/desk/accounts/accounting")

		with self.set_user(facility_user):
			bootinfo = new_boot()
			extend_bootinfo(bootinfo=bootinfo)
			self.assertTrue(bootinfo["healthbuk_is_facility_user"])
			self.assertEqual(bootinfo["healthbuk_dashboard_route"], "/desk/accounts/invoicing")

		with self.set_user(superadmin):
			bootinfo = new_boot()
			extend_bootinfo(bootinfo=bootinfo)
			self.assertFalse(bootinfo["healthbuk_is_facility_user"])
			self.assertIsNone(bootinfo["healthbuk_dashboard_route"])

	def test_platform_admin_boot_fills_missing_default_company_for_dashboard_filters(self):
		superadmin = self._make_user(
			"_hb_dashboard_boot_super@example.com",
			[SUPERADMIN_ROLE, "System Manager"],
		)
		bootinfo = {
			"user": {"defaults": {}},
			"sysdefaults": {"company": "", "default_company": ""},
			"module_sidebars": {},
		}
		with self.set_user(superadmin):
			extend_bootinfo(bootinfo=bootinfo)
		self.assertEqual(bootinfo["user"]["defaults"]["company"], PLATFORM)
		self.assertEqual(bootinfo["sysdefaults"]["company"], PLATFORM)
		self.assertEqual(bootinfo["sysdefaults"]["default_company"], PLATFORM)

	def test_menu_hides_disabled_module_shells_and_blocks_url_links(self):
		arena_admin = self._make_user(
			"_hb_shell_admin@example.com",
			[FACILITY_ADMIN_ROLE, FACILITY_USER_ROLE],
			company=ARENA,
		)
		boot = lambda: {
			"module_sidebars": {
				"Accounts": {
					"name": "Accounts",
					"module": "Accounts",
					"items": [
						{"link_type": "DocType", "link_to": "Account"},
						{"link_type": "DocType", "link_to": "Sales Order"},
						{"link_type": "Page", "link_to": "point-of-sale"},
					],
				},
				"Selling": {
					"name": "Selling",
					"module": "Selling",
					"items": [{"link_type": "DocType", "link_to": "Sales Order"}],
				},
			},
			"workspaces": {
				"pages": [
					{"name": "Accounting", "module": "Accounts"},
					{"name": "Selling", "module": "Selling"},
				]
			},
			"allowed_reports": {},
			"page_info": {},
			"dock": {},
			"app_data": [],
			"home_shell": "Selling",
		}
		self._set_modules(ARENA, {"Accounts"})
		with self.set_user(arena_admin):
			bootinfo = boot()
			extend_bootinfo(bootinfo=bootinfo)
			self.assertIn("Accounts", bootinfo["module_sidebars"])
			self.assertNotIn("Selling", bootinfo["module_sidebars"])
			account_links = {
				item.get("link_to")
				for item in bootinfo["module_sidebars"]["Accounts"]["items"]
			}
			self.assertIn("Account", account_links)
			self.assertNotIn("Sales Order", account_links)
			# Shared Selling + Accounts page is visible while Accounts is enabled.
			self.assertIn("point-of-sale", account_links)
			self.assertEqual(
				[page["name"] for page in bootinfo["workspaces"]["pages"]],
				["Accounting"],
			)
			# Opening the blocked URL directly still fails.
			with self.assertRaises(frappe.PermissionError):
				_guard_doctype_request("read", "Sales Order")
			_guard_doctype_request("read", "Account")

		# No module enabled: module shells disappear, shared masters stay usable.
		self._set_modules(ARENA, set())
		with self.set_user(arena_admin):
			bootinfo = boot()
			extend_bootinfo(bootinfo=bootinfo)
			self.assertNotIn("Accounts", bootinfo["module_sidebars"])
			self.assertNotIn("Selling", bootinfo["module_sidebars"])
			self.assertNotIn(
				"Accounting",
				[page["name"] for page in bootinfo["workspaces"]["pages"]],
			)
			_guard_doctype_request("read", "Customer")
			with self.assertRaises(frappe.PermissionError):
				_guard_doctype_request("read", "Account")

	# ------------------------------------------------------------------
	# Facility integration account
	# ------------------------------------------------------------------

	def _integration_superadmin(self):
		return self._make_user(
			"_hb_integration_super@example.com",
			[SUPERADMIN_ROLE, "System Manager"],
		)

	def _create_integration_company(self, name, abbr, enabled="Yes", email=None):
		doc = frappe.get_doc(
			{
				"doctype": "Company",
				"company_name": name,
				"abbr": abbr,
				"default_currency": "GHS",
				"country": "Ghana",
				"chart_of_accounts": "Standard",
				"create_chart_of_accounts_based_on": "Standard Template",
				"enabled_modules": [{"module_name": "Accounts"}],
				"integration_enabled": enabled,
				"integration_email": email,
			}
		)
		doc.insert(ignore_permissions=True)
		return frappe.get_doc("Company", doc.name)

	def _enable_arena_integration(self, email=None):
		doc = frappe.get_doc("Company", ARENA)
		doc.integration_enabled = "Yes"
		if email:
			doc.integration_email = email
		doc.save(ignore_permissions=True)
		return frappe.get_doc("Company", ARENA)

	def _integration_secret(self, user, company=ARENA):
		from frappe.utils.password import get_decrypted_password

		user_secret = get_decrypted_password(
			"User", user, "api_secret", raise_exception=False
		)
		company_secret = get_decrypted_password(
			"Company", company, "integration_secret_key", raise_exception=False
		)
		return user_secret, company_secret

	def _authenticate_api_key(self, api_key, api_secret):
		from frappe.auth import validate_api_key_secret

		old_login_manager = getattr(frappe.local, "login_manager", None)
		old_user = frappe.session.user
		try:
			frappe.local.login_manager = SimpleNamespace(user="Guest")
			validate_api_key_secret(api_key, api_secret)
			return frappe.session.user
		finally:
			frappe.local.login_manager = old_login_manager
			frappe.set_user(old_user)

	def test_superadmin_creates_facility_with_integration_account(self):
		from erpnext.healthbuk_tenancy import FACILITY_ROLE_CEILING, FORBIDDEN_FACILITY_ROLES
		from frappe.utils.password import get_decrypted_password

		superadmin = self._integration_superadmin()
		with self.set_user(superadmin):
			company = self._create_integration_company(
				"Alpha Integration Facility", "AIF"
			)
			self.assertEqual(company.integration_enabled, "Yes")
			self.assertEqual(
				company.integration_email, "alpha-integration@healthbuk.com"
			)
			user = company.integration_user
			self.assertEqual(user, company.integration_email)
			self.assertTrue(frappe.db.exists("User", user))
			self.assertEqual(frappe.db.get_value("User", user, "enabled"), 1)
			self.assertEqual(frappe.db.get_value("User", user, "first_name"), company.company_name)

			roles = set(
				frappe.get_all(
					"Has Role",
					filters={"parent": user, "parenttype": "User"},
					pluck="role",
					ignore_permissions=True,
				)
			)
			self.assertIn(FACILITY_USER_ROLE, roles)
			self.assertIn("Accounts User", roles)
			self.assertFalse(roles.intersection(FORBIDDEN_FACILITY_ROLES))
			self.assertTrue(roles.issubset(FACILITY_ROLE_CEILING))
			self.assertNotIn(FACILITY_ADMIN_ROLE, roles)

			permissions = frappe.get_all(
				"User Permission",
				filters={"user": user, "allow": "Company"},
				fields=["for_value", "is_default"],
				ignore_permissions=True,
			)
			self.assertEqual(len(permissions), 1)
			self.assertEqual(permissions[0].for_value, company.name)
			self.assertEqual(permissions[0].is_default, 1)

			self.assertTrue(company.integration_public_key)
			self.assertEqual(
				frappe.db.get_value("User", user, "api_key"),
				company.integration_public_key,
			)
			user_secret, company_secret = self._integration_secret(user, company.name)
			self.assertTrue(user_secret)
			self.assertEqual(user_secret, company_secret)
			self.assertEqual(
				frappe.db.get_value(
					"Company", company.name, "integration_secret_key"
				),
				"*" * len(company_secret),
			)
			self.assertFalse(
				frappe.get_meta("Company").get_field("integration_password")
			)
			self.assertIsNone(get_decrypted_password(
				"Company", company.name, "integration_password", raise_exception=False
			))

	def test_superadmin_creates_facility_with_integration_off_by_default(self):
		superadmin = self._integration_superadmin()
		with self.set_user(superadmin):
			company = self._create_integration_company(
				"Beta Integration Facility", "BIF", enabled="No"
			)
			self.assertEqual(company.integration_enabled, "No")
			self.assertFalse(company.integration_email)
			self.assertFalse(company.integration_user)
			self.assertFalse(company.integration_public_key)
			self.assertFalse(company.integration_secret_key)
			self.assertFalse(
				frappe.db.exists("User", "beta-integration@healthbuk.com")
			)

	def test_integration_email_generation_and_collision(self):
		from erpnext.healthbuk_integration import generate_integration_email

		self.assertEqual(
			generate_integration_email("Qwerty Clinic"),
			"qwerty-integration@healthbuk.com",
		)
		self.assertEqual(
			generate_integration_email("  St. Mary's Clinic "),
			"st-integration@healthbuk.com",
		)
		superadmin = self._integration_superadmin()
		with self.set_user(superadmin):
			self._make_user("qwerty-integration@healthbuk.com", [FACILITY_USER_ROLE])
			self.assertEqual(
				generate_integration_email("Qwerty Clinic"),
				"qwerty-integration2@healthbuk.com",
			)

	def test_superadmin_can_override_integration_email(self):
		superadmin = self._integration_superadmin()
		custom_email = "arena-custom-integration@healthbuk.com"
		with self.set_user(superadmin):
			company = self._enable_arena_integration(email=custom_email)
			self.assertEqual(company.integration_email, custom_email)
			self.assertEqual(company.integration_user, custom_email)
			self.assertTrue(frappe.db.exists("User", custom_email))
			self.assertTrue(company.integration_public_key)
			self.assertTrue(self._integration_secret(custom_email, ARENA)[1])

	def test_disabling_and_re_enabling_integration_rotates_keys(self):
		from frappe.utils.password import get_decrypted_password

		superadmin = self._integration_superadmin()
		with self.set_user(superadmin):
			company = self._enable_arena_integration()
			user = company.integration_user
			old_key = company.integration_public_key
			old_secret = get_decrypted_password(
				"Company", ARENA, "integration_secret_key", raise_exception=False
			)

			doc = frappe.get_doc("Company", ARENA)
			doc.integration_enabled = "No"
			doc.save(ignore_permissions=True)
			disabled = frappe.get_doc("Company", ARENA)
			self.assertEqual(disabled.integration_enabled, "No")
			self.assertEqual(disabled.integration_user, user)
			self.assertFalse(disabled.integration_public_key)
			self.assertFalse(disabled.integration_secret_key)
			self.assertTrue(frappe.db.exists("User", user))
			self.assertEqual(frappe.db.get_value("User", user, "enabled"), 0)
			self.assertFalse(frappe.db.get_value("User", user, "api_key"))
			self.assertFalse(
				get_decrypted_password(
					"User", user, "api_secret", raise_exception=False
				)
			)
			self.assertFalse(
				get_decrypted_password(
					"Company", ARENA, "integration_secret_key", raise_exception=False
				)
			)

			doc = frappe.get_doc("Company", ARENA)
			doc.integration_enabled = "Yes"
			doc.save(ignore_permissions=True)
			re_enabled = frappe.get_doc("Company", ARENA)
			self.assertEqual(re_enabled.integration_user, user)
			self.assertEqual(frappe.db.get_value("User", user, "enabled"), 1)
			self.assertNotEqual(re_enabled.integration_public_key, old_key)
			new_secret = get_decrypted_password(
				"Company", ARENA, "integration_secret_key", raise_exception=False
			)
			self.assertTrue(new_secret)
			self.assertNotEqual(new_secret, old_secret)
			user_secret, company_secret = self._integration_secret(user, ARENA)
			self.assertEqual(user_secret, new_secret)
			self.assertEqual(company_secret, new_secret)
			self.assertEqual(
				frappe.db.get_value("User", user, "api_key"),
				re_enabled.integration_public_key,
			)

	def test_rotate_integration_credentials_without_saving_form(self):
		from erpnext.healthbuk_integration import rotate_integration_credentials
		from frappe.utils.password import get_decrypted_password

		superadmin = self._integration_superadmin()
		with self.set_user(superadmin):
			company = self._enable_arena_integration()
			user = company.integration_user
			old_key = company.integration_public_key
			old_secret = get_decrypted_password(
				"Company", ARENA, "integration_secret_key", raise_exception=False
			)
			modified_before = frappe.db.get_value("Company", ARENA, "modified")

			result = rotate_integration_credentials(company=ARENA)
			self.assertNotEqual(result["api_key"], old_key)
			self.assertNotEqual(result["api_secret"], old_secret)

			rotated = frappe.get_doc("Company", ARENA)
			self.assertEqual(rotated.integration_public_key, result["api_key"])
			self.assertEqual(
				frappe.db.get_value("Company", ARENA, "modified"), modified_before
			)
			self.assertEqual(
				frappe.db.get_value("User", user, "api_key"), result["api_key"]
			)
			user_secret, company_secret = self._integration_secret(user, ARENA)
			self.assertEqual(user_secret, result["api_secret"])
			self.assertEqual(company_secret, result["api_secret"])

			from frappe.auth import validate_api_key_secret

			with self.assertRaises(frappe.AuthenticationError):
				validate_api_key_secret(old_key, old_secret)

			old_user = frappe.session.user
			try:
				authed_user = self._authenticate_api_key(
					result["api_key"], result["api_secret"]
				)
			finally:
				frappe.set_user(old_user)
			self.assertEqual(authed_user, user)

	def test_email_change_renames_integration_user(self):
		superadmin = self._integration_superadmin()
		new_email = "renamed-arena-integration@healthbuk.com"
		with self.set_user(superadmin):
			company = self._enable_arena_integration()
			old_user = company.integration_user
			old_creation = frappe.db.get_value("User", old_user, "creation")
			old_roles = set(
				frappe.get_all(
					"Has Role",
					filters={"parent": old_user, "parenttype": "User"},
					pluck="role",
					ignore_permissions=True,
				)
			)
			public_key = company.integration_public_key
			old_secret = self._integration_secret(old_user, ARENA)[0]

			doc = frappe.get_doc("Company", ARENA)
			doc.integration_email = new_email
			doc.save(ignore_permissions=True)
			renamed = frappe.get_doc("Company", ARENA)
			self.assertFalse(frappe.db.exists("User", old_user))
			self.assertTrue(frappe.db.exists("User", new_email))
			self.assertEqual(renamed.integration_user, new_email)
			self.assertEqual(renamed.integration_email, new_email)
			self.assertEqual(
				frappe.db.get_value("User", new_email, "creation"), old_creation
			)
			new_roles = set(
				frappe.get_all(
					"Has Role",
					filters={"parent": new_email, "parenttype": "User"},
					pluck="role",
					ignore_permissions=True,
				)
			)
			self.assertEqual(new_roles, old_roles)
			permissions = frappe.get_all(
				"User Permission",
				filters={"user": new_email, "allow": "Company"},
				pluck="for_value",
				ignore_permissions=True,
			)
			self.assertEqual(permissions, [ARENA])
			self.assertEqual(renamed.integration_public_key, public_key)
			self.assertEqual(
				self._integration_secret(new_email, ARENA)[0], old_secret
			)

			taken_email = "_hb_taken_integration@example.com"
			self._make_user(taken_email, [FACILITY_USER_ROLE])
			doc = frappe.get_doc("Company", ARENA)
			doc.integration_email = taken_email
			with self.assertRaises(frappe.ValidationError):
				doc.save(ignore_permissions=True)
			self.assertTrue(frappe.db.exists("User", new_email))

	def test_facility_admin_integration_access_is_read_only_and_scoped(self):
		from erpnext.healthbuk_integration import (
			get_integration_credentials,
			rotate_integration_credentials,
		)

		superadmin = self._integration_superadmin()
		facility_admin = self._make_user(
			"_hb_integration_facility_admin@example.com",
			[FACILITY_ADMIN_ROLE, FACILITY_USER_ROLE],
			company=ARENA,
		)
		facility_user = self._make_user(
			"_hb_integration_facility_user@example.com",
			[FACILITY_USER_ROLE],
			company=ARENA,
		)
		with self.set_user(superadmin):
			company = self._enable_arena_integration(
				email="facility-copy-integration@healthbuk.com"
			)
			user = company.integration_user
			user_secret, company_secret = self._integration_secret(user, ARENA)

		with self.set_user(facility_admin):
			credentials = get_integration_credentials(company=ARENA)
			self.assertEqual(credentials["integration_email"], company.integration_email)
			self.assertEqual(credentials["integration_user"], user)
			self.assertEqual(
				credentials["integration_public_key"], company.integration_public_key
			)
			self.assertEqual(credentials["integration_secret_key"], company_secret)
			self.assertEqual(company_secret, user_secret)

			with self.assertRaises(frappe.PermissionError):
				get_integration_credentials(company=PLATFORM)
			with self.assertRaises(frappe.PermissionError):
				rotate_integration_credentials(company=ARENA)

			mutations = {
				"integration_enabled": "No",
				"integration_email": "tampered-integration@healthbuk.com",
				"integration_user": "Administrator",
				"integration_public_key": "tampered-public-key",
				"integration_secret_key": "tampered-secret-key",
			}
			for fieldname, value in mutations.items():
				doc = frappe.get_doc("Company", ARENA)
				doc.set(fieldname, value)
				with self.assertRaises(frappe.PermissionError, msg=fieldname):
					doc.save(ignore_permissions=True)

			# Ordinary facility saves still work and preserve server-managed fields.
			doc = frappe.get_doc("Company", ARENA)
			doc.save()
			self.assertEqual(
				frappe.db.get_value("Company", ARENA, "integration_user"), user
			)

			# Facility admins cannot edit the integration user either.
			user_doc = frappe.get_doc("User", user)
			user_doc.enabled = 0
			with self.assertRaises(frappe.PermissionError):
				user_doc.save(ignore_permissions=True)

		with self.set_user(facility_user):
			with self.assertRaises(frappe.PermissionError):
				get_integration_credentials(company=ARENA)

		with self.set_user(user):
			with self.assertRaises(frappe.PermissionError):
				get_integration_credentials(company=ARENA)

	def test_integration_user_is_scoped_to_its_facility_via_api_keys(self):
		from erpnext.healthbuk_tenancy import _has_document_permission

		superadmin = self._integration_superadmin()
		with self.set_user(superadmin):
			company = self._enable_arena_integration(
				email="scoped-integration@healthbuk.com"
			)
			user = company.integration_user
			api_key = company.integration_public_key
			api_secret = self._integration_secret(user, ARENA)[0]

		authed_user = self._authenticate_api_key(api_key, api_secret)
		self.assertEqual(authed_user, user)
		arena_invoice = frappe._dict(
			doctype="Sales Invoice", name="_Test Integration Arena SI", company=ARENA
		)
		other_invoice = frappe._dict(
			doctype="Sales Invoice", name="_Test Integration Other SI", company=PLATFORM
		)
		with self.set_user(authed_user):
			self.assertEqual(get_allowed_companies(authed_user), {ARENA})
			self.assertTrue(
				_has_document_permission(arena_invoice, "read", authed_user)
			)
			self.assertFalse(
				_has_document_permission(other_invoice, "read", authed_user)
			)
			self.assertNotEqual(
				get_permission_query_conditions(authed_user, "Sales Invoice"), "1=0"
			)

	def test_integration_user_cannot_receive_platform_roles(self):
		superadmin = self._integration_superadmin()
		with self.set_user(superadmin):
			company = self._enable_arena_integration()
			user = company.integration_user
			for role in (
				"System Manager",
				SUPERADMIN_ROLE,
				FACILITY_ADMIN_ROLE,
				"Administrator",
			):
				if not frappe.db.exists("Role", role):
					continue
				user_doc = frappe.get_doc("User", user)
				user_doc.append("roles", {"role": role})
				with self.assertRaises(frappe.PermissionError, msg=role):
					user_doc.save(ignore_permissions=True)
			roles = set(
				frappe.get_all(
					"Has Role",
					filters={"parent": user, "parenttype": "User"},
					pluck="role",
					ignore_permissions=True,
				)
			)
			for foreign_role in ("System Manager", SUPERADMIN_ROLE, FACILITY_ADMIN_ROLE):
				self.assertNotIn(foreign_role, roles)
			self.assertIn(FACILITY_USER_ROLE, roles)

	def test_integration_failure_rolls_back_facility_and_user(self):
		superadmin = self._integration_superadmin()
		with self.set_user(superadmin):
			with patch(
				"erpnext.healthbuk_integration._ensure_integration_keys",
				side_effect=RuntimeError("simulated key failure"),
			):
				with self.assertRaises(frappe.ValidationError) as raised:
					self._create_integration_company(
						"Gammax Integration Facility", "GIFX"
					)
			self.assertIn(
				"Could not set up the CashBuk integration account",
				str(raised.exception),
			)
			self.assertFalse(
				frappe.db.exists("Company", "Gammax Integration Facility")
			)
			self.assertFalse(
				frappe.db.exists("User", "gammax-integration@healthbuk.com")
			)
