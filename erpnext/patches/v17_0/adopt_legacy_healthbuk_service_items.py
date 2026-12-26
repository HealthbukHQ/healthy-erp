import frappe

from erpnext.healthbuk_erp_setup import (
	SERVICE_ITEM_CATEGORIES,
	ensure_integration_id_fields,
	ensure_shared_service_items,
	service_item_integration_id,
)


def _legacy_service_item(category: str) -> str | None:
	"""Return the untagged Item the pre-tag setup created for ``category``.

	The old setup created items with ``item_code == item_name == item_group == category``
	and no ``integration_id``. An unrelated product that merely shares the code sits in a
	different Item Group, so the group check keeps this from hijacking it.
	"""
	rows = frappe.get_all(
		"Item",
		filters={"name": category},
		fields=["name", "item_group", "is_stock_item", "restrict_to_companies", "integration_id"],
		ignore_permissions=True,
	)
	for item in rows:
		if item.integration_id:
			continue
		if item.item_group == category and not item.is_stock_item and not item.restrict_to_companies:
			return item.name
	return None


def execute():
	ensure_integration_id_fields()
	for category in SERVICE_ITEM_CATEGORIES:
		tag = service_item_integration_id(category)
		legacy = _legacy_service_item(category)
		if not legacy:
			continue
		if not frappe.db.exists("Item", {"integration_id": tag}):
			# Adopt the pre-tag item so no "HealthBuk Service - ..." duplicate is created.
			frappe.db.set_value("Item", legacy, "integration_id", tag, update_modified=False)
		else:
			# A tagged item already exists, so the untagged leftover duplicates it.
			# Keep it for old vouchers but stop it being used for new documents.
			frappe.db.set_value("Item", legacy, "disabled", 1, update_modified=False)
	# Align adopted items and create any category that has no item yet.
	ensure_shared_service_items()
