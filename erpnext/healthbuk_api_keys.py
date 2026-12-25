# Copyright (c) 2026, Frappe Technologies Pvt. Ltd. and contributors
# For license information, please see license.txt

"""Facility API key authentication.

Each facility has one ``Facility API Credential`` holding a public key and an
encrypted secret key.  The secret is stored in Frappe's ``Password`` field
storage (``__Auth``), encrypted with the site key, so a Facility Admin can copy
it again later while it is never returned by ordinary document reads.  A
Facility Admin can generate the pair and rotate it; there is no expiry.
Rotation replaces both keys and the previous pair stops working immediately.

External apps authenticate with::

	Authorization: Facility <public_key>:<secret_key>

The request then runs as the Facility Admin who last rotated the key, so
normal permissions and facility tenancy checks apply to every API call.
"""

from __future__ import annotations

import hmac
import secrets

import frappe
from frappe import _
from frappe.utils import get_datetime, now_datetime
from frappe.utils.password import get_decrypted_password

from erpnext.healthbuk_tenancy import (
	FACILITY_ADMIN_ROLE,
	get_allowed_companies,
	get_default_company_for_user,
	is_facility_admin,
	is_platform_admin,
)

CREDENTIAL_DOCTYPE = "Facility API Credential"
AUTHORIZATION_SCHEME = "facility"
PUBLIC_KEY_PREFIX = "hb_pub_"
SECRET_KEY_PREFIX = "hb_sec_"
LAST_USED_UPDATE_INTERVAL = 60  # seconds


# ---------------------------------------------------------------------------
# Key helpers
# ---------------------------------------------------------------------------


def _generate_public_key() -> str:
	return PUBLIC_KEY_PREFIX + secrets.token_urlsafe(24)


def _generate_secret_key() -> str:
	return SECRET_KEY_PREFIX + secrets.token_urlsafe(32)


def _verify_secret(secret: str, stored_secret: str | None) -> bool:
	if not stored_secret:
		return False
	return hmac.compare_digest(secret, stored_secret)


# ---------------------------------------------------------------------------
# Facility admin API
# ---------------------------------------------------------------------------


def _require_facility_admin() -> str:
	user = frappe.session.user
	if not user or user == "Guest" or not is_facility_admin(user):
		frappe.throw(
			_("Only a Facility Admin can manage API keys."), frappe.PermissionError
		)
	return user


def _resolve_company(user: str, company: str | None) -> str:
	allowed = get_allowed_companies(user) or set()
	if not allowed:
		frappe.throw(_("You do not have access to any facility."), frappe.PermissionError)
	if company:
		if company not in allowed or company in _platform_facilities():
			frappe.throw(_("You do not have access to this facility."), frappe.PermissionError)
		return company
	if len(allowed) == 1:
		return next(iter(allowed))
	default_company = get_default_company_for_user(user)
	if default_company in allowed:
		return default_company
	frappe.throw(_("Select a facility."), frappe.ValidationError)


def _platform_facilities() -> set[str]:
	return set(
		frappe.get_all(
			"Company",
			filters={"is_platform_facility": 1},
			pluck="name",
			ignore_permissions=True,
		)
	)


@frappe.whitelist(methods=["GET", "POST"])
def get_credential_state() -> dict:
	"""Return the API credential status of every facility the admin can manage."""
	user = _require_facility_admin()
	allowed = sorted(get_allowed_companies(user) or set())
	platform_facilities = _platform_facilities()
	allowed = [company for company in allowed if company not in platform_facilities]

	rows = {}
	if allowed:
		for row in frappe.get_all(
			CREDENTIAL_DOCTYPE,
			filters={"company": ("in", allowed)},
			fields=[
				"company",
				"public_key",
				"secret_key",
				"user",
				"last_used",
				"rotated_on",
			],
			ignore_permissions=True,
		):
			rows[row.company] = row

	companies = []
	for company in allowed:
		row = rows.get(company)
		companies.append(
			{
				"company": company,
				"exists": bool(row),
				"has_keys": bool(row and row.public_key and row.secret_key),
				"public_key": row.public_key if row else None,
				"user": row.user if row else None,
				"last_used": row.last_used if row else None,
				"rotated_on": row.rotated_on if row else None,
			}
		)
	return {
		"companies": companies,
		"default_company": get_default_company_for_user(user),
	}


@frappe.whitelist(methods=["POST"])
def rotate_credential(company: str | None = None) -> dict:
	"""Generate the first key pair for a facility, or rotate the existing one.

	The secret key is returned for immediate display and stored encrypted in
	the credential's Password field for later copies by a Facility Admin.
	"""
	user = _require_facility_admin()
	company = _resolve_company(user, company)

	doc_name = frappe.db.get_value(CREDENTIAL_DOCTYPE, {"company": company}, "name")
	if doc_name:
		doc = frappe.get_doc(CREDENTIAL_DOCTYPE, doc_name, ignore_permissions=True)
	else:
		doc = frappe.get_doc({"doctype": CREDENTIAL_DOCTYPE, "company": company})
		doc.insert(ignore_permissions=True)

	public_key = _generate_public_key()
	secret_key = _generate_secret_key()

	doc.public_key = public_key
	doc.user = user
	doc.rotated_on = now_datetime()
	doc.secret_key = secret_key
	doc.save(ignore_permissions=True)

	return {
		"company": company,
		"public_key": public_key,
		"secret_key": secret_key,
	}


@frappe.whitelist(methods=["POST"])
def get_credential_secret(company: str | None = None) -> str:
	"""Return the stored secret key for a facility so its admin can copy it."""
	user = _require_facility_admin()
	company = _resolve_company(user, company)

	doc_name = frappe.db.get_value(CREDENTIAL_DOCTYPE, {"company": company}, "name")
	if not doc_name:
		frappe.throw(
			_("No API keys have been generated for this facility."),
			frappe.DoesNotExistError,
		)

	secret_key = get_decrypted_password(
		CREDENTIAL_DOCTYPE, doc_name, "secret_key", raise_exception=False
	)
	if not secret_key:
		frappe.throw(
			_(
				"The API secret for this facility is missing. Rotate the keys to generate a new pair."
			),
			frappe.ValidationError,
		)
	return secret_key


# ---------------------------------------------------------------------------
# Request authentication
# ---------------------------------------------------------------------------


def _parse_authorization_header() -> tuple[str, str] | None:
	header = frappe.get_request_header("Authorization") or ""
	scheme, separator, token = header.strip().partition(" ")
	if not separator or scheme.lower() != AUTHORIZATION_SCHEME:
		return None
	public_key, separator, secret_key = token.strip().partition(":")
	if not separator or not public_key or not secret_key:
		raise frappe.AuthenticationError
	return public_key, secret_key


def _get_credential_by_public_key(public_key: str) -> dict | None:
	return frappe.db.get_value(
		CREDENTIAL_DOCTYPE,
		{"public_key": public_key},
		["name", "company", "user", "last_used"],
		as_dict=True,
	)


def _record_last_used(credential: dict) -> None:
	now = now_datetime()
	last_used = get_datetime(credential.last_used) if credential.last_used else None
	if last_used and (now - last_used).total_seconds() < LAST_USED_UPDATE_INTERVAL:
		return
	frappe.db.set_value(
		CREDENTIAL_DOCTYPE,
		credential.name,
		"last_used",
		now,
		update_modified=False,
	)


def authenticate() -> None:
	"""``auth_hooks`` entry point: authenticate ``Authorization: Facility ...``."""
	parsed = _parse_authorization_header()
	if not parsed:
		return
	public_key, secret_key = parsed

	credential = _get_credential_by_public_key(public_key)
	if not credential:
		raise frappe.AuthenticationError

	stored_secret = get_decrypted_password(
		CREDENTIAL_DOCTYPE, credential.name, "secret_key", raise_exception=False
	)
	if not _verify_secret(secret_key, stored_secret):
		raise frappe.AuthenticationError

	user = credential.user
	if (
		not user
		or not frappe.db.get_value("User", user, "enabled")
		or FACILITY_ADMIN_ROLE not in set(frappe.get_roles(user))
		or is_platform_admin(user)
	):
		raise frappe.AuthenticationError

	allowed = get_allowed_companies(user) or set()
	if credential.company not in allowed:
		raise frappe.AuthenticationError

	frappe.set_user(user)
	_record_last_used(credential)
