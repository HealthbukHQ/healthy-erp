"""HealthBuk deployment-mode helpers.

HealthBuk ERP runs in two modes from one codebase:

``cloud``
	The shared HealthBuk platform.  A superadmin manages many facilities
	(ERPNext Companies) from one site.

``self_hosted``
	A single-tenant installation for one facility.  The installation is
	limited to one Company/Facility and the local administrator manages it.

The mode comes from ``site_config.json`` first, then the
``HEALTHBUK_DEPLOYMENT_MODE`` environment variable, and defaults to ``cloud``.

Licensing notes for a later phase
---------------------------------
The single-tenant check lives in :func:`validate_single_facility`, called from
``Company.validate``.  When licence enforcement is added, validate the licence
there (and in the self-hosted bootstrap path) before allowing the first
Company.  The UI gate is in ``erpnext/setup/doctype/company/company_list.js``
and the setup wizard in ``erpnext/public/js/setup_wizard.js``.  Keep the check
server-side: hiding the button is not enforcement.
"""

from __future__ import annotations

import os

import frappe
from frappe import _

DEFAULT_DEPLOYMENT_MODE = "cloud"
CLOUD = "cloud"
SELF_HOSTED = "self_hosted"
VALID_DEPLOYMENT_MODES = {CLOUD, SELF_HOSTED}


def get_deployment_mode() -> str:
	mode = (
		frappe.conf.get("healthbuk_deployment_mode")
		or os.environ.get("HEALTHBUK_DEPLOYMENT_MODE")
		or DEFAULT_DEPLOYMENT_MODE
	)
	mode = str(mode).strip().lower().replace("-", "_")
	return mode if mode in VALID_DEPLOYMENT_MODES else DEFAULT_DEPLOYMENT_MODE


def is_cloud() -> bool:
	return get_deployment_mode() == CLOUD


def is_self_hosted() -> bool:
	return get_deployment_mode() == SELF_HOSTED


def validate_single_facility(doc):
	"""Refuse a second Company/Facility in a self-hosted installation."""
	if not is_self_hosted() or not doc.is_new():
		return
	existing = frappe.get_all(
		"Company",
		filters={"name": ("!=", doc.name or "")},
		limit=1,
		pluck="name",
	)
	if existing:
		frappe.throw(
			_(
				"This is a single-tenant HealthBuk installation. Only one Facility can be created."
			),
			frappe.PermissionError,
			title=_("Single-Tenant Installation"),
		)
