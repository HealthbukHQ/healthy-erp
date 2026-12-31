import frappe
from frappe.www.desk import get_context as _get_desk_context

no_cache = 1


def get_context(context):
	_get_desk_context(context)
	request = getattr(frappe.local, "request", None)
	if request and (request.path or "").rstrip("/") == "/desk":
		boot = context.get("boot") if isinstance(context, dict) else None
		route = boot.get("healthbuk_dashboard_route") if isinstance(boot, dict) else None
		if route:
			frappe.flags.redirect_location = route
			raise frappe.Redirect(302)
	return context
