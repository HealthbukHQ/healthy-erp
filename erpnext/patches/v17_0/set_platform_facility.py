import frappe

from erpnext.healthbuk import is_cloud


def execute():
	if not is_cloud():
		return
	if frappe.db.exists("Company", "HealthBuk"):
		frappe.db.set_value(
			"Company", "HealthBuk", "is_platform_facility", 1, update_modified=False
		)
		return

	# Fresh cloud installs may name the first (operator) facility during setup.
	# If no platform facility is marked yet and there is only one company, mark it.
	if not frappe.db.exists("Company", {"is_platform_facility": 1}):
		companies = frappe.get_all("Company", pluck="name", order_by="creation asc", limit_page_length=2)
		if len(companies) == 1:
			frappe.db.set_value("Company", companies[0], "is_platform_facility", 1, update_modified=False)
