from frappe.www.login import get_context as _get_login_context

no_cache = True


def get_context(context):
	_get_login_context(context)
	context.body_class = "hb-auth-page"
	return context
