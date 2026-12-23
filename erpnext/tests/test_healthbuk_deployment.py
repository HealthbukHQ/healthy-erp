from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase

from erpnext.healthbuk import get_deployment_mode, is_self_hosted, validate_single_facility


class TestHealthBukDeployment(IntegrationTestCase):
	def test_deployment_mode_defaults_to_cloud(self):
		with patch.dict(frappe.conf, {"healthbuk_deployment_mode": "cloud"}):
			self.assertEqual(get_deployment_mode(), "cloud")
			self.assertFalse(is_self_hosted())

	def test_unknown_deployment_mode_falls_back_to_cloud(self):
		with patch.dict(frappe.conf, {"healthbuk_deployment_mode": "something-else"}):
			self.assertEqual(get_deployment_mode(), "cloud")

	def test_cloud_allows_more_than_one_facility(self):
		doc = frappe.new_doc("Company")
		doc.company_name = "Another Facility"
		with (
			patch.dict(frappe.conf, {"healthbuk_deployment_mode": "cloud"}),
			patch("erpnext.healthbuk.frappe.get_all", return_value=["Existing Facility"]),
		):
			validate_single_facility(doc)

	def test_self_hosted_allows_the_first_facility(self):
		doc = frappe.new_doc("Company")
		doc.company_name = "First Facility"
		with (
			patch.dict(frappe.conf, {"healthbuk_deployment_mode": "self_hosted"}),
			patch("erpnext.healthbuk.frappe.get_all", return_value=[]),
		):
			validate_single_facility(doc)

	def test_self_hosted_blocks_a_second_facility(self):
		doc = frappe.new_doc("Company")
		doc.company_name = "Second Facility"
		with (
			patch.dict(frappe.conf, {"healthbuk_deployment_mode": "self_hosted"}),
			patch("erpnext.healthbuk.frappe.get_all", return_value=["Existing Facility"]),
		):
			self.assertRaises(frappe.PermissionError, validate_single_facility, doc)
