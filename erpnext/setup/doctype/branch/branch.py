# Copyright (c) 2015, Frappe Technologies Pvt. Ltd. and Contributors
# License: GNU General Public License v3. See license.txt


import frappe
from frappe import _
from frappe.model.document import Document


class Branch(Document):
	# begin: auto-generated types
	# This code is auto-generated. Do not modify anything in this block.

	from typing import TYPE_CHECKING

	if TYPE_CHECKING:
		from frappe.types import DF

		branch: DF.Data
		company: DF.Link | None
	# end: auto-generated types

	def autoname(self):
		if not self.company:
			try:
				from erpnext.healthbuk_tenancy import get_default_company_for_user

				self.company = get_default_company_for_user(frappe.session.user) or None
			except Exception:
				pass
		if self.company:
			abbr = frappe.get_cached_value("Company", self.company, "abbr")
			self.name = f"{self.branch} - {abbr}"
		else:
			self.name = self.branch

	def validate(self):
		if not self.is_new() and self.has_value_changed("company"):
			frappe.throw(_("Branch company cannot be changed"))
