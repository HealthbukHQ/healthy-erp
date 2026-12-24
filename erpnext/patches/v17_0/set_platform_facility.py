import frappe

from erpnext.healthbuk import is_cloud


def execute():
	if not is_cloud():
		return
	if frappe.db.exists("Company", "HealthBuk"):
		frappe.db.set_value(
			"Company", "HealthBuk", "is_platform_facility", 1, update_modified=False
		)
