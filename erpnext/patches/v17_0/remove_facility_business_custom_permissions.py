from erpnext.healthbuk_install import (
	ensure_custom_permissions,
	ensure_facility_owned_setup_fields,
	ensure_platform_admin_roles,
	remove_business_custom_permissions,
)
from erpnext.healthbuk_tenancy import sync_all_facility_module_roles


def execute():
	ensure_facility_owned_setup_fields()
	remove_business_custom_permissions()
	sync_all_facility_module_roles()
	ensure_platform_admin_roles()
	ensure_custom_permissions()
