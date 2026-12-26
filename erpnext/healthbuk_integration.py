# Copyright (c) 2026, Frappe Technologies Pvt. Ltd. and contributors
# For license information, please see license.txt

"""HealthBuk facility integration accounts (API-key access for HealthBuk apps).

Each facility can have one dedicated ERPNext ``User`` with API keys.  The public
key and an encrypted copy of the secret are stored on the Company so a facility
admin can copy the connection details later.  There is no integration password:
authentication uses ERPNext's built-in API key/secret pair.
"""

from __future__ import annotations

import re

import frappe
from frappe import _

INTEGRATION_EMAIL_DOMAIN = "healthbuk.com"
INTEGRATION_EMAIL_SUFFIX = "-integration"
INTEGRATION_SAVEPOINT = "healthbuk_integration_sync"


def _normalize_email(value) -> str:
	return (value or "").strip().lower()


def _company_name(company) -> str:
	if isinstance(company, str):
		return company
	if not company:
		return ""
	if isinstance(company, dict):
		return company.get("name") or ""
	return company.get("name") or getattr(company, "name", "") or ""


def _load_company_doc(company):
	if isinstance(company, str):
		return frappe.get_doc("Company", company)
	if getattr(company, "doctype", None) == "Company":
		return company
	return frappe.get_doc("Company", _company_name(company))


def _require_integration_manager(message: str | None = None):
	from erpnext.healthbuk_modules import can_manage_facility_modules

	if can_manage_facility_modules(frappe.session.user):
		return
	frappe.throw(
		message
		or _("Only the HealthBuk superadmin can manage facility integration settings."),
		frappe.PermissionError,
	)


def _is_integration_manager() -> bool:
	from erpnext.healthbuk_modules import can_manage_facility_modules

	return bool(can_manage_facility_modules(frappe.session.user))


def _is_dummy_password(value) -> bool:
	value = str(value or "")
	return bool(value) and set(value) == {"*"}


def _secret_changed(new_value, old_value) -> bool:
	new_value = new_value or ""
	old_value = old_value or ""
	if new_value == old_value:
		return False
	if _is_dummy_password(new_value) and _is_dummy_password(old_value):
		return False
	return True


def _slugify_first_word(company_name) -> str:
	if not isinstance(company_name, str):
		company_name = _company_name(company_name) or getattr(
			company_name, "company_name", ""
		)
	name = (company_name or "").strip()
	first_word = name.split()[0] if name else "facility"
	slug = re.sub(r"[^a-z0-9-]+", "-", first_word.lower())
	slug = re.sub(r"-{2,}", "-", slug).strip("-")
	return slug or "facility"


def _user_email_in_use(email: str, exclude_user: str | None = None) -> bool:
	email = _normalize_email(email)
	if not email:
		return False
	user_name = frappe.db.get_value("User", {"email": email}, "name")
	if not user_name and frappe.db.exists("User", email):
		user_name = email
	return bool(user_name and user_name != exclude_user)


def _user_email_of(user: str) -> str:
	email = _normalize_email(frappe.db.get_value("User", user, "email"))
	return email or _normalize_email(user)


def _assert_valid_email(email: str):
	from frappe.utils import validate_email_address

	try:
		validate_email_address(email, throw=True)
	except Exception:
		frappe.throw(_("Enter a valid Integration Email."), frappe.ValidationError)


def _assert_email_available(email: str, exclude_user: str | None = None):
	if _user_email_in_use(email, exclude_user=exclude_user):
		frappe.throw(
			_("The integration email {0} is already in use.").format(email),
			frappe.ValidationError,
		)


def _allowed_integration_roles() -> set[str]:
	from erpnext.healthbuk_tenancy import (
		FACILITY_ADMIN_ROLE,
		FACILITY_ROLE_CEILING,
		FACILITY_USER_ROLE,
	)

	return (set(FACILITY_ROLE_CEILING) - {FACILITY_ADMIN_ROLE}) | {FACILITY_USER_ROLE}


def _assert_allowed_roles(roles: set[str]):
	from erpnext.healthbuk_tenancy import FORBIDDEN_FACILITY_ROLES

	allowed = _allowed_integration_roles()
	disallowed = roles - allowed
	forbidden = roles.intersection(FORBIDDEN_FACILITY_ROLES)
	if disallowed or forbidden:
		frappe.throw(
			_("The integration user cannot have the role(s): {0}").format(
				", ".join(sorted(disallowed | forbidden))
			),
			frappe.PermissionError,
		)


def is_integration_user(user: str | None) -> bool:
	if not user:
		return False
	return bool(frappe.db.exists("Company", {"integration_user": user}))


def validate_integration_user_roles(user_or_doc):
	"""Reject roles outside the facility ceiling (including platform roles)."""
	if isinstance(user_or_doc, str):
		roles = set(
			frappe.get_all(
				"Has Role",
				filters={"parent": user_or_doc, "parenttype": "User"},
				pluck="role",
				ignore_permissions=True,
			)
		)
	else:
		roles = {row.role for row in (user_or_doc.get("roles") or []) if row.get("role")}
	_assert_allowed_roles(roles)


def generate_integration_email(company_name: str, exclude_user: str | None = None) -> str:
	"""Generate the default integration email from the facility name.

	The first word of the facility name is lowercased and cleaned to
	``a-z0-9-``, then suffixed with ``-integration`` at ``healthbuk.com``.  A
	number is appended when the address is already used by another user.
	"""
	slug = _slugify_first_word(company_name)
	base_local = f"{slug}{INTEGRATION_EMAIL_SUFFIX}"
	candidate = f"{base_local}@{INTEGRATION_EMAIL_DOMAIN}"
	if not _user_email_in_use(candidate, exclude_user=exclude_user):
		return candidate
	counter = 2
	while True:
		candidate = f"{base_local}{counter}@{INTEGRATION_EMAIL_DOMAIN}"
		if not _user_email_in_use(candidate, exclude_user=exclude_user):
			return candidate
		counter += 1


@frappe.whitelist(methods=["POST"])
def suggest_integration_email(company_name: str) -> str:
	_require_integration_manager()
	return generate_integration_email(company_name)


def _clear_doc_integration_fields(doc, keep_email: bool = False):
	if not keep_email:
		doc.set("integration_email", None)
	doc.set("integration_user", None)
	doc.set("integration_public_key", None)
	doc.set("integration_secret_key", None)


def _release_savepoint(savepoint: str | None):
	if not savepoint:
		return
	release = getattr(frappe.db, "release_savepoint", None)
	if not release:
		return
	if frappe.db.db_type == "postgres":
		# Postgres aborts the whole transaction on any failed statement, even
		# one this function swallows - releasing a savepoint that is already
		# gone poisoned the test bootstrap with InFailedSqlTransaction. There
		# is no catalog to check first, and skipping is harmless: an
		# unreleased savepoint disappears when the transaction ends.
		return
	try:
		release(savepoint)
	except Exception:
		pass


def _rollback_savepoint(savepoint: str | None):
	if not savepoint:
		return
	try:
		frappe.db.rollback(save_point=savepoint)
	except Exception:
		pass
	_release_savepoint(savepoint)


def validate_company_integration(doc, method=None):
	"""Validate and guard the facility integration fields on Company save."""
	if getattr(doc, "doctype", None) != "Company":
		return
	from erpnext.healthbuk_modules import can_manage_facility_modules

	can_manage = bool(can_manage_facility_modules(frappe.session.user))
	previous = doc.get_doc_before_save()
	doc.flags.healthbuk_integration_savepoint = None

	_validate_company_integration_fields(doc, previous, can_manage)

	# Take the savepoint after validation and before the Company row is
	# written so an integration failure during on_update rolls the whole
	# facility save back, not only the integration user.
	if can_manage and hasattr(frappe.db, "savepoint"):
		savepoint = f"healthbuk_company_integration_{frappe.generate_hash(length=10)}"
		frappe.db.savepoint(savepoint)
		doc.flags.healthbuk_integration_savepoint = savepoint


def _validate_company_integration_fields(doc, previous, can_manage: bool):
	enabled = (doc.get("integration_enabled") or "No").strip()
	if enabled not in ("No", "Yes"):
		frappe.throw(
			_("Integration Account must be either No or Yes."), frappe.ValidationError
		)
	doc.set("integration_enabled", enabled)

	if not previous:
		if enabled == "No":
			_clear_doc_integration_fields(doc)
			return
		if not can_manage:
			frappe.throw(
				_("Only the HealthBuk superadmin can enable the integration account."),
				frappe.PermissionError,
			)
		email = _normalize_email(doc.get("integration_email"))
		if not email:
			email = generate_integration_email(
				doc.get("company_name") or doc.get("name") or ""
			)
		_assert_valid_email(email)
		_assert_email_available(email)
		doc.set("integration_email", email)
		doc.set("integration_user", None)
		doc.set("integration_public_key", None)
		doc.set("integration_secret_key", None)
		return

	prev_enabled = (previous.get("integration_enabled") or "No").strip()
	prev_email = _normalize_email(previous.get("integration_email"))
	new_email = _normalize_email(doc.get("integration_email"))
	prev_user = previous.get("integration_user") or None
	prev_public_key = previous.get("integration_public_key") or ""
	prev_secret = previous.get("integration_secret_key")

	changed_fields = []
	if enabled != prev_enabled:
		changed_fields.append("Integration Account")
	if new_email != prev_email:
		changed_fields.append("Integration Email")
	if (doc.get("integration_user") or "") != (prev_user or ""):
		changed_fields.append("Integration User")
	if (doc.get("integration_public_key") or "") != prev_public_key:
		changed_fields.append("Integration Public Key")
	if _secret_changed(doc.get("integration_secret_key"), prev_secret):
		changed_fields.append("Integration Secret Key")

	if not can_manage:
		if changed_fields:
			frappe.throw(
				_(
					"Only the HealthBuk superadmin can change the facility integration settings ({0})."
				).format(", ".join(changed_fields)),
				frappe.PermissionError,
			)
		# Keep server-managed values unchanged on ordinary facility saves.
		doc.set("integration_enabled", prev_enabled)
		doc.set("integration_email", previous.get("integration_email"))
		doc.set("integration_user", prev_user)
		doc.set("integration_public_key", previous.get("integration_public_key"))
		doc.set("integration_secret_key", prev_secret)
		return

	# User, public key and encrypted secret are server-managed.  Ignore direct
	# submissions; the on_update sync (or rotation method) writes them.
	doc.set("integration_user", prev_user)
	doc.set("integration_public_key", previous.get("integration_public_key"))
	doc.set("integration_secret_key", prev_secret)

	if enabled == "No":
		target_email = new_email or prev_email
		if target_email:
			_assert_valid_email(target_email)
			if target_email != prev_email or prev_user:
				_assert_email_available(target_email, exclude_user=prev_user)
		doc.set("integration_email", target_email or None)
		return

	target_email = new_email
	if not target_email:
		if prev_user and frappe.db.exists("User", prev_user):
			target_email = _user_email_of(prev_user)
		if not target_email:
			target_email = generate_integration_email(
				doc.get("company_name") or doc.get("name") or "",
				exclude_user=prev_user,
			)
	_assert_valid_email(target_email)
	_assert_email_available(target_email, exclude_user=prev_user)
	doc.set("integration_email", target_email)


def sync_company_integration(doc, method=None):
	"""Create, enable, disable or rename the integration user on Company save."""
	if getattr(doc, "doctype", None) != "Company":
		return
	if not _is_integration_manager():
		return

	previous = doc.get_doc_before_save()
	enabled = (doc.get("integration_enabled") or "No").strip()
	prev_user = (previous.get("integration_user") if previous else None) or None
	target_email = _normalize_email(doc.get("integration_email"))

	savepoint = getattr(doc.flags, "healthbuk_integration_savepoint", None)
	if not savepoint and hasattr(frappe.db, "savepoint"):
		savepoint = f"healthbuk_company_integration_{frappe.generate_hash(length=10)}"
		frappe.db.savepoint(savepoint)
		doc.flags.healthbuk_integration_savepoint = savepoint

	try:
		if enabled == "No":
			if previous and prev_user:
				if frappe.db.exists("User", prev_user):
					current_email = _user_email_of(prev_user)
					if target_email and current_email and target_email != current_email:
						rename_integration_user(doc, prev_user, target_email)
				else:
					doc.set("integration_user", None)
					frappe.db.set_value(
						"Company",
						doc.name,
						"integration_user",
						None,
						update_modified=False,
					)
			if previous:
				disable_integration_user(doc)
			else:
				_clear_company_copies(doc)
		else:
			if previous and prev_user:
				if frappe.db.exists("User", prev_user):
					current_email = _user_email_of(prev_user)
					if target_email and current_email and target_email != current_email:
						rename_integration_user(doc, prev_user, target_email)
				else:
					doc.set("integration_user", None)
			create_or_enable_integration_user(doc)
	except Exception:
		_rollback_savepoint(savepoint)
		doc.flags.healthbuk_integration_savepoint = None
		raise
	else:
		_release_savepoint(savepoint)
		doc.flags.healthbuk_integration_savepoint = None


def _ensure_user_enabled(user: str):
	user_doc = frappe.get_doc("User", user)
	if user_doc.enabled:
		return
	user_doc.enabled = 1
	user_doc.flags.ignore_permissions = True
	user_doc.save(ignore_permissions=True)


def _ensure_company_user_permission(user: str, company: str):
	from frappe.permissions import add_user_permission

	rows = frappe.get_all(
		"User Permission",
		filters={"user": user, "allow": "Company"},
		fields=["name", "for_value", "is_default"],
		ignore_permissions=True,
	)
	matching = next((row for row in rows if row.for_value == company), None)
	for row in rows:
		if row.for_value != company:
			frappe.delete_doc(
				"User Permission", row.name, ignore_permissions=True, force=True
			)
	if not matching:
		previous_skip = getattr(frappe.flags, "healthbuk_skip_policy", False)
		frappe.flags.healthbuk_skip_policy = True
		try:
			add_user_permission(
				"Company",
				company,
				user,
				ignore_permissions=True,
				is_default=1,
			)
		finally:
			frappe.flags.healthbuk_skip_policy = previous_skip
	elif not matching.is_default:
		frappe.db.set_value(
			"User Permission", matching.name, "is_default", 1, update_modified=False
		)
	frappe.defaults.set_user_default("company", company, user=user)


def _ensure_integration_roles(user: str):
	from erpnext.healthbuk_tenancy import (
		FACILITY_USER_ROLE,
		_ensure_user_roles,
		sync_user_facility_module_roles,
	)

	validate_integration_user_roles(user)
	_ensure_user_roles(user, {FACILITY_USER_ROLE})
	sync_user_facility_module_roles(user)
	validate_integration_user_roles(user)


def _ensure_integration_user_ready(user: str, company: str):
	_ensure_user_enabled(user)
	_ensure_company_user_permission(user, company)
	_ensure_integration_roles(user)


def _generate_user_api_keys(user: str) -> tuple[str, str]:
	user_doc = frappe.get_doc("User", user)
	api_key = frappe.generate_hash(length=15)
	api_secret = frappe.generate_hash(length=15)
	user_doc.api_key = api_key
	user_doc.api_secret = api_secret
	user_doc.flags.ignore_permissions = True
	user_doc.save(ignore_permissions=True)
	return api_key, api_secret


def _ensure_integration_keys(user: str, company: str) -> tuple[str, str]:
	from frappe.utils.password import get_decrypted_password

	existing_key = frappe.db.get_value("User", user, "api_key")
	existing_secret = get_decrypted_password(
		"User", user, "api_secret", raise_exception=False
	)
	company_public_key = frappe.db.get_value(
		"Company", company, "integration_public_key"
	)
	company_secret = get_decrypted_password(
		"Company", company, "integration_secret_key", raise_exception=False
	)
	user_enabled = frappe.db.get_value("User", user, "enabled")
	if (
		existing_key
		and existing_secret
		and user_enabled
		and company_public_key == existing_key
		and company_secret == existing_secret
	):
		return existing_key, existing_secret
	return _generate_user_api_keys(user)


def _store_company_credentials(
	company: str, doc, user: str, email: str, api_key: str, api_secret: str
):
	from frappe.utils.password import remove_encrypted_password, set_encrypted_password

	if api_secret:
		set_encrypted_password(
			"Company", company, api_secret, "integration_secret_key"
		)
	else:
		remove_encrypted_password("Company", company, "integration_secret_key")
	masked_secret = "*" * len(api_secret or "")
	values = {
		"integration_user": user,
		"integration_email": email,
		"integration_public_key": api_key,
		"integration_secret_key": masked_secret or None,
	}
	frappe.db.set_value("Company", company, values, update_modified=False)
	if doc is not None and not isinstance(doc, str):
		for fieldname, value in values.items():
			doc.set(fieldname, value)
	try:
		frappe.clear_document_cache("Company", company)
	except Exception:
		pass


def _clear_company_copies(doc):
	from frappe.utils.password import get_decrypted_password, remove_encrypted_password

	company = _company_name(doc)
	has_secret = bool(
		get_decrypted_password(
			"Company", company, "integration_secret_key", raise_exception=False
		)
	)
	public_key = frappe.db.get_value("Company", company, "integration_public_key")
	masked_secret = frappe.db.get_value(
		"Company", company, "integration_secret_key"
	)
	if has_secret or public_key or masked_secret:
		remove_encrypted_password("Company", company, "integration_secret_key")
		frappe.db.set_value(
			"Company",
			company,
			{"integration_public_key": None, "integration_secret_key": None},
			update_modified=False,
		)
	if doc is not None and not isinstance(doc, str):
		doc.set("integration_public_key", None)
		doc.set("integration_secret_key", None)


def _create_integration_user(doc, email: str) -> str:
	from erpnext.healthbuk_tenancy import FACILITY_USER_ROLE

	facility_name = (doc.get("company_name") or doc.get("name") or email).strip()
	user_doc = frappe.get_doc(
		{
			"doctype": "User",
			"email": email,
			"first_name": facility_name,
			"enabled": 1,
			"send_welcome_email": 0,
			"user_type": "System User",
			"roles": [{"role": FACILITY_USER_ROLE}],
		}
	)
	user_doc.flags.ignore_permissions = True
	user_doc.insert(ignore_permissions=True)
	return user_doc.name


def _delete_created_integration_user(user: str):
	if not user or not frappe.db.exists("User", user):
		return
	try:
		for row in frappe.get_all(
			"User Permission",
			filters={"user": user},
			pluck="name",
			ignore_permissions=True,
		):
			frappe.db.delete("User Permission", {"name": row})
		frappe.delete_doc("User", user, ignore_permissions=True, force=True)
	except Exception:
		pass


def create_or_enable_integration_user(company) -> str:
	"""Create or re-enable the facility integration user and sync its keys."""
	_require_integration_manager()
	doc = _load_company_doc(company)
	company_name = doc.name
	email = _normalize_email(doc.get("integration_email"))
	linked_user = doc.get("integration_user") or None
	if linked_user and not frappe.db.exists("User", linked_user):
		linked_user = None
	if linked_user and not email:
		email = _user_email_of(linked_user)
	if not email:
		email = generate_integration_email(
			doc.get("company_name") or company_name, exclude_user=linked_user
		)
	_assert_valid_email(email)
	_assert_email_available(email, exclude_user=linked_user)

	savepoint = INTEGRATION_SAVEPOINT
	used_savepoint = False
	created_user = None
	try:
		if hasattr(frappe.db, "savepoint"):
			frappe.db.savepoint(savepoint)
			used_savepoint = True
		if linked_user:
			current_email = _user_email_of(linked_user)
			if current_email and current_email != email:
				linked_user = rename_integration_user(doc, linked_user, email)
			user = linked_user
		else:
			user = _create_integration_user(doc, email)
			created_user = user
		_ensure_integration_user_ready(user, company_name)
		api_key, api_secret = _ensure_integration_keys(user, company_name)
		_store_company_credentials(
			company_name, doc, user, email, api_key, api_secret
		)
		try:
			frappe.cache.hdel("roles", user)
			frappe.cache.hdel("user_permissions", user)
			frappe.cache.hdel("bootinfo", user)
		except Exception:
			pass
	except Exception as exc:
		if used_savepoint:
			_rollback_savepoint(savepoint)
		if created_user:
			_delete_created_integration_user(created_user)
		frappe.throw(
			_(
				"Could not set up the HealthBuk integration account for {0}: {1}"
			).format(company_name, exc),
			frappe.ValidationError,
		)
	else:
		if used_savepoint:
			_release_savepoint(savepoint)
	return user


def disable_integration_user(company):
	"""Disable the integration user and clear its keys and Company copies."""
	_require_integration_manager()
	doc = _load_company_doc(company)
	company_name = doc.name
	user = doc.get("integration_user") or frappe.db.get_value(
		"Company", company_name, "integration_user"
	)
	if user and frappe.db.exists("User", user):
		from frappe.utils.password import get_decrypted_password

		user_doc = frappe.get_doc("User", user)
		secret = get_decrypted_password(
			"User", user, "api_secret", raise_exception=False
		)
		changed = False
		if user_doc.enabled:
			user_doc.enabled = 0
			changed = True
		if user_doc.api_key:
			user_doc.api_key = None
			changed = True
		if secret:
			changed = True
		if changed:
			user_doc.api_secret = None
			user_doc.flags.ignore_permissions = True
			user_doc.save(ignore_permissions=True)
	_clear_company_copies(doc)
	return user


def rename_integration_user(company, old_email: str, new_email: str) -> str:
	"""Rename the existing integration user, keeping its roles and permissions."""
	_require_integration_manager()
	doc = _load_company_doc(company)
	company_name = doc.name
	old_email = _normalize_email(old_email)
	new_email = _normalize_email(new_email)
	if not new_email:
		frappe.throw(_("Integration Email is required."), frappe.ValidationError)
	_assert_valid_email(new_email)
	if old_email == new_email:
		return old_email
	old_name = old_email
	if not frappe.db.exists("User", old_name):
		old_name = frappe.db.get_value("User", {"email": old_email}, "name")
		if not old_name:
			frappe.throw(
				_("Integration user {0} does not exist.").format(old_email),
				frappe.ValidationError,
			)
		if _normalize_email(old_name) == new_email:
			return new_email
	_assert_email_available(new_email, exclude_user=old_name)
	from frappe.model.rename_doc import rename_doc

	new_user = (
		rename_doc(
			"User",
			old_name,
			new_email,
			force=True,
			ignore_permissions=True,
			show_alert=False,
		)
		or new_email
	)
	new_user = _normalize_email(new_user)
	values = {"integration_user": new_user, "integration_email": new_email}
	frappe.db.set_value("Company", company_name, values, update_modified=False)
	doc.set("integration_user", new_user)
	doc.set("integration_email", new_email)
	try:
		frappe.clear_document_cache("Company", company_name)
		for user_name in {old_name, new_user}:
			frappe.cache.hdel("roles", user_name)
			frappe.cache.hdel("user_permissions", user_name)
			frappe.cache.hdel("bootinfo", user_name)
	except Exception:
		pass
	return new_user


@frappe.whitelist(methods=["POST"])
def rotate_integration_credentials(company: str) -> dict:
	"""Regenerate the integration user's API key and secret (superadmin only)."""
	_require_integration_manager(
		_("Only the HealthBuk superadmin can rotate integration credentials.")
	)
	company_name = _company_name(company)
	if not frappe.db.exists("Company", company_name):
		frappe.throw(_("Facility {0} does not exist.").format(company_name))
	row = frappe.db.get_value(
		"Company",
		company_name,
		["integration_enabled", "integration_user", "integration_email"],
		as_dict=True,
	)
	if not row or row.integration_enabled != "Yes" or not row.integration_user:
		frappe.throw(
			_("Enable the integration account before rotating its keys."),
			frappe.ValidationError,
		)
	user = row.integration_user
	if not frappe.db.exists("User", user):
		frappe.throw(
			_("The integration user for this facility does not exist."),
			frappe.ValidationError,
		)
	_ensure_integration_user_ready(user, company_name)
	validate_integration_user_roles(user)
	api_key, api_secret = _generate_user_api_keys(user)
	_store_company_credentials(
		company_name,
		None,
		user,
		row.integration_email or _user_email_of(user),
		api_key,
		api_secret,
	)
	try:
		frappe.cache.hdel("roles", user)
		frappe.cache.hdel("user_permissions", user)
		frappe.cache.hdel("bootinfo", user)
	except Exception:
		pass
	return {"api_key": api_key, "api_secret": api_secret}


@frappe.whitelist(methods=["POST"])
def get_integration_credentials(company: str) -> dict:
	"""Return the integration user, public key and decrypted secret copy.

	Allowed for the HealthBuk superadmin or a Facility Admin of the same
	facility.  The plaintext secret is never part of the normal Company form.
	"""
	from frappe.utils.password import get_decrypted_password

	company_name = _company_name(company)
	if not frappe.db.exists("Company", company_name):
		frappe.throw(_("Facility {0} does not exist.").format(company_name))
	user = frappe.session.user
	if not _is_integration_manager():
		from erpnext.healthbuk_tenancy import get_allowed_companies, is_facility_admin

		allowed = get_allowed_companies(user) or set()
		if not (is_facility_admin(user) and company_name in allowed):
			frappe.throw(
				_(
					"You do not have permission to view the integration credentials for this facility."
				),
				frappe.PermissionError,
			)
	row = frappe.db.get_value(
		"Company",
		company_name,
		[
			"integration_enabled",
			"integration_email",
			"integration_user",
			"integration_public_key",
		],
		as_dict=True,
	)
	if not row or row.integration_enabled != "Yes" or not row.integration_user:
		frappe.throw(
			_("The integration account is not enabled for this facility."),
			frappe.ValidationError,
		)
	secret = get_decrypted_password(
		"Company", company_name, "integration_secret_key", raise_exception=False
	)
	if not secret:
		frappe.throw(
			_("Integration credentials are not available for this facility."),
			frappe.ValidationError,
		)
	return {
		"integration_enabled": "Yes",
		"integration_email": row.integration_email or _user_email_of(row.integration_user),
		"integration_user": row.integration_user,
		"integration_public_key": row.integration_public_key or "",
		"integration_secret_key": secret,
	}


def validate_integration_user_roles_on_save(doc, method=None):
	"""User validate hook: keep integration users inside the facility ceiling."""
	if getattr(doc, "doctype", None) != "User":
		return
	if doc.is_new() or not is_integration_user(doc.name):
		return
	validate_integration_user_roles(doc)
	if not _is_integration_manager():
		frappe.throw(
			_("The integration user is managed by the HealthBuk superadmin."),
			frappe.PermissionError,
		)
