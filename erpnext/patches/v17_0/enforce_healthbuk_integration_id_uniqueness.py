import frappe

from erpnext.healthbuk_erp_setup import ensure_integration_id_uniqueness_indexes


def execute():
	previous = getattr(frappe.flags, "healthbuk_skip_policy", False)
	frappe.flags.healthbuk_skip_policy = True
	try:
		ensure_integration_id_uniqueness_indexes()
	finally:
		frappe.flags.healthbuk_skip_policy = previous
