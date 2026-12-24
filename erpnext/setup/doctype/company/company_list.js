// HealthBuk: a self-hosted installation is single-tenant, so the Facility
// list must not offer "Add Company". The server-side gate is in
// `erpnext.healthbuk.validate_single_facility`.
frappe.listview_settings["Company"] = {
	onload(listview) {
		if (frappe.boot.healthbuk_deployment_mode === "self_hosted") {
			listview.page.clear_primary_action();
			listview.page.btn_primary_action?.hide();
		}
	},
};
