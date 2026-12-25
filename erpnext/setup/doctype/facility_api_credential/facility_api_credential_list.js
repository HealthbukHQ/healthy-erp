// Copyright (c) 2026, Frappe Technologies Pvt. Ltd. and contributors
// For license information, please see license.txt

// List view loads only `_list.js`, not the form script, so the shared helpers
// used by the list action live here as well.

frappe.provide("erpnext.healthbuk_api_keys");

Object.assign(erpnext.healthbuk_api_keys, {
	show_keys(dialog_result) {
		const esc = frappe.utils.escape_html;
		const public_key = esc(dialog_result.public_key || "");
		const secret_key = esc(dialog_result.secret_key || "");
		const dialog = new frappe.ui.Dialog({
			title: __("API Keys for {0}", [esc(dialog_result.company || "")]),
			size: "large",
			fields: [
				{
					fieldtype: "HTML",
					fieldname: "keys_html",
					options: `
						<div class="hb-api-keys">
							<p class="text-muted">${__(
								"Send these keys with every API request as the Authorization header: Facility &lt;public key&gt;:&lt;secret key&gt;."
							)}</p>
							<div class="form-group">
								<label>${__("Public Key")}</label>
								<div class="input-group">
									<input type="text" class="form-control" readonly value="${public_key}" data-hb-key="public">
									<span class="input-group-btn">
										<button class="btn btn-default btn-sm hb-copy-key" data-hb-key="public">${__("Copy")}</button>
									</span>
								</div>
							</div>
							<div class="form-group">
								<label>${__("Secret Key")}</label>
								<div class="input-group">
									<input type="text" class="form-control" readonly value="${secret_key}" data-hb-key="secret">
									<span class="input-group-btn">
										<button class="btn btn-default btn-sm hb-copy-key" data-hb-key="secret">${__("Copy")}</button>
									</span>
								</div>
							</div>
							<div class="alert alert-warning">
								${__(
									"Copy the secret key now and store it securely. A Facility Admin can copy it again later from this credential page."
								)}
							</div>
						</div>
					`,
				},
			],
			primary_action_label: __("Done"),
			primary_action() {
				dialog.hide();
				frappe.set_route("List", "Facility API Credential");
				window.location.reload();
			},
		});
		dialog.show();
		dialog.$wrapper.on("click", ".hb-copy-key", (event) => {
			const which = $(event.currentTarget).attr("data-hb-key");
			const value = which === "secret" ? dialog_result.secret_key : dialog_result.public_key;
			frappe.utils.copy_to_clipboard(value);
		});
	},

	rotate(company, has_keys) {
		const message = has_keys
			? __(
					"Rotating the API keys for {0} replaces both keys immediately. The current keys stop working right away.",
					[frappe.utils.escape_html(company)]
			  )
			: __("Generate an API key pair for {0}?", [frappe.utils.escape_html(company)]);
		frappe.confirm(message, () => {
			frappe.call({
				method: "erpnext.healthbuk_api_keys.rotate_credential",
				type: "POST",
				args: { company },
				freeze: true,
				freeze_message: __("Generating API keys..."),
				callback(r) {
					if (r && r.message) {
						erpnext.healthbuk_api_keys.show_keys(r.message);
					}
				},
			});
		});
	},

	open() {
		frappe.call({
			method: "erpnext.healthbuk_api_keys.get_credential_state",
			type: "GET",
			callback(r) {
				const companies = (r && r.message && r.message.companies) || [];
				if (!companies.length) {
					frappe.msgprint(__("You do not have access to any facility."));
					return;
				}
				if (companies.length === 1) {
					erpnext.healthbuk_api_keys.rotate(companies[0].company, companies[0].has_keys);
					return;
				}
				const dialog = new frappe.ui.Dialog({
					title: __("Select Facility"),
					fields: [
						{
							fieldtype: "Select",
							fieldname: "company",
							label: __("Facility"),
							reqd: 1,
							options: companies.map((row) => row.company).join("\n"),
							default: r.message.default_company || companies[0].company,
						},
					],
					primary_action_label: __("Continue"),
					primary_action(values) {
						dialog.hide();
						const row = companies.find((item) => item.company === values.company);
						erpnext.healthbuk_api_keys.rotate(values.company, row && row.has_keys);
					},
				});
				dialog.show();
			},
		});
	},
});

frappe.listview_settings["Facility API Credential"] = {
	onload(listview) {
		listview.page.add_inner_button(__("Generate / Rotate API Keys"), () => {
			erpnext.healthbuk_api_keys.open();
		});
	},
};
