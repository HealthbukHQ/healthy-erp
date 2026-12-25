# Copyright (c) 2026, Frappe Technologies Pvt. Ltd. and contributors
# For license information, please see license.txt

from contextlib import contextmanager
from unittest.mock import patch

import frappe
from frappe.permissions import add_user_permission
from frappe.tests import IntegrationTestCase
from frappe.utils.password import get_decrypted_password

from erpnext.healthbuk_api_keys import (
	CREDENTIAL_DOCTYPE,
	authenticate,
	get_credential_secret,
	get_credential_state,
	rotate_credential,
)
from erpnext.healthbuk_install import (
	FACILITY_ADMIN_ROLE,
	FACILITY_USER_ROLE,
	SUPERADMIN_ROLE,
)
from erpnext.healthbuk_modules import clear_module_cache
from erpnext.healthbuk_tenancy import get_allowed_companies

ARENA = "HB API Arena Hospital"
CLINIC = "HB API Clinic"


class TestHealthBukAPIKeys(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		for company, abbr in ((ARENA, "HAA"), (CLINIC, "HAC")):
			if not frappe.db.exists("Company", company):
				frappe.get_doc(
					{
						"doctype": "Company",
						"company_name": company,
						"abbr": abbr,
						"default_currency": "GHS",
						"country": "Ghana",
						"chart_of_accounts": "Standard",
						"create_chart_of_accounts_based_on": "Standard Template",
						"enabled_modules": [{"module_name": "Accounts"}],
					}
				).insert(ignore_permissions=True)

	def tearDown(self):
		frappe.set_user("Administrator")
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
				"first_name": "HealthBuk API Test",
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

	def _admin(self, company=ARENA, suffix="arena"):
		return self._make_user(
			f"_hb_api_{suffix}_admin@example.com",
			[FACILITY_ADMIN_ROLE],
			company=company,
		)

	@contextmanager
	def authenticated_with(self, header):
		old_user = frappe.session.user
		try:
			frappe.set_user("Guest")
			with patch("frappe.get_request_header", return_value=header):
				yield
		finally:
			frappe.set_user(old_user)

	def _header(self, result):
		return f"Facility {result['public_key']}:{result['secret_key']}"

	def test_generate_and_rotate_keys(self):
		admin = self._admin()
		with self.set_user(admin):
			state = get_credential_state()
			row = next(item for item in state["companies"] if item["company"] == ARENA)
			self.assertFalse(row["exists"])
			self.assertFalse(row["has_keys"])

			first = rotate_credential(ARENA)
			self.assertTrue(first["public_key"].startswith("hb_pub_"))
			self.assertTrue(first["secret_key"].startswith("hb_sec_"))

			stored = get_decrypted_password(
				CREDENTIAL_DOCTYPE, ARENA, "secret_key", raise_exception=False
			)
			self.assertEqual(stored, first["secret_key"])

			doc = frappe.get_doc(CREDENTIAL_DOCTYPE, ARENA)
			self.assertEqual(doc.public_key, first["public_key"])
			self.assertEqual(doc.user, admin)
			self.assertNotEqual(doc.secret_key, first["secret_key"])
			self.assertTrue(set(doc.secret_key or "") <= {"*"})
			self.assertEqual(doc.get_password("secret_key"), first["secret_key"])

			state = get_credential_state()
			row = next(item for item in state["companies"] if item["company"] == ARENA)
			self.assertTrue(row["has_keys"])
			self.assertEqual(row["public_key"], first["public_key"])

			second = rotate_credential(ARENA)
			self.assertNotEqual(second["public_key"], first["public_key"])
			self.assertNotEqual(second["secret_key"], first["secret_key"])

		with self.authenticated_with(self._header(first)):
			with self.assertRaises(frappe.AuthenticationError):
				authenticate()
		with self.authenticated_with(self._header(second)):
			authenticate()
			self.assertEqual(frappe.session.user, admin)

	def test_authenticate_sets_facility_admin_and_updates_last_used(self):
		admin = self._admin()
		with self.set_user(admin):
			keys = rotate_credential(ARENA)
		self.assertIsNone(frappe.db.get_value(CREDENTIAL_DOCTYPE, ARENA, "last_used"))

		with self.authenticated_with(self._header(keys)):
			authenticate()
			self.assertEqual(frappe.session.user, admin)
			self.assertEqual(get_allowed_companies(admin), {ARENA})

		self.assertIsNotNone(frappe.db.get_value(CREDENTIAL_DOCTYPE, ARENA, "last_used"))

	def test_authentication_rejects_bad_keys_and_ignores_other_schemes(self):
		admin = self._admin()
		with self.set_user(admin):
			keys = rotate_credential(ARENA)

		for header in (
			f"Facility {keys['public_key']}:wrong-secret",
			"Facility hb_pub_unknown:anything",
			f"Facility {keys['public_key']}",
			"Facility :secret",
		):
			with self.authenticated_with(header):
				with self.assertRaises(frappe.AuthenticationError, msg=header):
					authenticate()
				self.assertEqual(frappe.session.user, "Guest")

		with self.authenticated_with("Bearer some-oauth-token"):
			authenticate()
			self.assertEqual(frappe.session.user, "Guest")

	def test_key_cannot_be_used_after_owner_loses_facility_admin_role(self):
		admin = self._admin()
		with self.set_user(admin):
			keys = rotate_credential(ARENA)

		frappe.db.delete(
			"Has Role", {"parent": admin, "role": FACILITY_ADMIN_ROLE}
		)
		frappe.clear_cache(user=admin)

		with self.authenticated_with(self._header(keys)):
			with self.assertRaises(frappe.AuthenticationError):
				authenticate()

	def test_only_facility_admin_can_manage_keys(self):
		admin = self._admin()
		staff = self._make_user(
			"_hb_api_staff@example.com", [FACILITY_USER_ROLE], company=ARENA
		)
		clinic_admin = self._admin(company=CLINIC, suffix="clinic")
		superadmin = self._make_user(
			"_hb_api_superadmin@example.com", [SUPERADMIN_ROLE, "System Manager"]
		)

		with self.set_user(admin):
			keys = rotate_credential(ARENA)

		for user in (staff, superadmin, "Guest"):
			with self.set_user(user):
				with self.assertRaises(frappe.PermissionError):
					get_credential_state()
				with self.assertRaises(frappe.PermissionError):
					rotate_credential(ARENA)

		with self.set_user(clinic_admin):
			with self.assertRaises(frappe.PermissionError):
				rotate_credential(ARENA)
			clinic_keys = rotate_credential(CLINIC)
			self.assertEqual(clinic_keys["company"], CLINIC)

		self.assertEqual(
			frappe.db.get_value(CREDENTIAL_DOCTYPE, ARENA, "public_key"),
			keys["public_key"],
		)

	def test_facility_admin_has_read_only_access_and_cannot_read_secret(self):
		admin = self._admin()
		clinic_admin = self._admin(company=CLINIC, suffix="clinic")
		with self.set_user(admin):
			keys = rotate_credential(ARENA)
		with self.set_user(clinic_admin):
			rotate_credential(CLINIC)

		with self.set_user(admin):
			self.assertTrue(frappe.has_permission(CREDENTIAL_DOCTYPE, "read"))
			self.assertFalse(frappe.has_permission(CREDENTIAL_DOCTYPE, "write"))
			self.assertFalse(frappe.has_permission(CREDENTIAL_DOCTYPE, "create"))
			self.assertFalse(frappe.has_permission(CREDENTIAL_DOCTYPE, "delete"))

			visible = frappe.get_list(
				CREDENTIAL_DOCTYPE,
				fields=["name", "company", "public_key"],
				limit_page_length=0,
			)
			self.assertEqual([row.company for row in visible], [ARENA])
			self.assertEqual(visible[0].public_key, keys["public_key"])

			listed = frappe.get_list(
				CREDENTIAL_DOCTYPE,
				fields=["name", "company", "secret_key"],
				limit_page_length=0,
			)
			self.assertNotIn(keys["secret_key"], str(listed))
			self.assertTrue(set(listed[0].secret_key or "") <= {"*"})

			doc = frappe.get_doc(CREDENTIAL_DOCTYPE, ARENA)
			doc.check_permission("read")
			fields = doc.as_dict()
			self.assertNotIn(keys["secret_key"], str(fields))
			self.assertTrue(set(fields.get("secret_key") or "") <= {"*"})

	def test_facility_admin_can_copy_secret_only_for_own_facility(self):
		admin = self._admin()
		clinic_admin = self._admin(company=CLINIC, suffix="clinic")
		staff = self._make_user(
			"_hb_api_staff_copy@example.com", [FACILITY_USER_ROLE], company=ARENA
		)
		superadmin = self._make_user(
			"_hb_api_superadmin_copy@example.com", [SUPERADMIN_ROLE, "System Manager"]
		)
		with self.set_user(admin):
			keys = rotate_credential(ARENA)
			self.assertEqual(get_credential_secret(ARENA), keys["secret_key"])
			with self.assertRaises(frappe.PermissionError):
				get_credential_secret(CLINIC)

		with self.set_user(clinic_admin):
			with self.assertRaises(frappe.PermissionError):
				get_credential_secret(ARENA)

		for user in (staff, superadmin, "Guest"):
			with self.set_user(user):
				with self.assertRaises(frappe.PermissionError, msg=user):
					get_credential_secret(ARENA)
