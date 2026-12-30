from frappe.www.update_password import get_context as _get_update_password_context

no_cache = 1


def get_context(context):
	_get_update_password_context(context)
	context.body_class = "hb-auth-page"
	return context
