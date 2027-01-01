from frappe.www.switch_account import get_context as _get_switch_account_context

no_cache = 1


def get_context(context):
	_get_switch_account_context(context)
	context.body_class = "hb-auth-page"
	return context
