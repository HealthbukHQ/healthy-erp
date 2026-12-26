import frappe

from erpnext.healthbuk_erp_setup import ensure_erp_integration_setup


def execute():
	previous = getattr(frappe.flags, "healthbuk_skip_policy", False)
	frappe.flags.healthbuk_skip_policy = True
	try:
		ensure_erp_integration_setup()
	finally:
		frappe.flags.healthbuk_skip_policy = previous
