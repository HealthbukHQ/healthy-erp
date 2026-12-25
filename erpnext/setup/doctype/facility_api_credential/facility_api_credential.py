# Copyright (c) 2026, Frappe Technologies Pvt. Ltd. and contributors
# For license information, please see license.txt

from frappe.model.document import Document


class FacilityAPICredential(Document):
	"""API key pair for one facility.

	Keys are only written through :mod:`erpnext.healthbuk_api_keys`.  Facility
	Admins have read-only access so they can view and copy the masked keys and
	rotate the pair; they can never create or edit records directly.
	"""
