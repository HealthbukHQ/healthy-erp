// Copyright (c) 2026, Frappe Technologies Pvt. Ltd. and contributors
// For license information, please see license.txt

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
});

function add_copy_button(frm, fieldname, get_value) {
	const field = frm.fields_dict[fieldname];
	if (!field) {
		return;
	}
	const $wrapper = field.$wrapper.find(".control-input-wrapper");
	if (!$wrapper.length) {
		return;
	}
	$wrapper.css({
		display: "flex",
		alignItems: "center",
		gap: "8px",
	});
	$wrapper.find(".control-value, .control-input").css({
		flex: "1",
		minWidth: "0",
		marginBottom: "0",
	});
	$wrapper.find(".hb-field-copy").remove();

	const $button = $(
		`<button type="button" class="btn btn-default btn-sm hb-field-copy">${__("Copy")}</button>`
	);
	$button.on("click", async () => {
		$button.prop("disabled", true);
		try {
			const value = await get_value();
			if (!value) {
				frappe.msgprint(__("No value is available to copy."));
				return;
			}
			frappe.utils.copy_to_clipboard(value);
		} catch (e) {
			// frappe.call already reports server-side errors.
		} finally {
			$button.prop("disabled", false);
		}
	});
	$wrapper.append($button);
}

function get_secret_key(frm) {
	return new Promise((resolve, reject) => {
		frappe.call({
			method: "erpnext.healthbuk_api_keys.get_credential_secret",
			type: "POST",
			args: { company: frm.doc.company },
			callback(r) {
				if (r && r.message) {
					resolve(r.message);
				} else {
					reject(new Error("Missing secret key"));
				}
			},
			error() {
				reject(new Error("Unable to fetch secret key"));
			},
		});
	});
}

frappe.ui.form.on("Facility API Credential", {
	refresh(frm) {
		frm.disable_save();
		if (!frm.doc.company) {
			return;
		}
		frm.set_intro(
			__(
				"Only a Facility Admin can view, copy, or rotate these keys. Rotating invalidates the current keys immediately."
			)
		);
		frm
			.add_custom_button(__("Rotate API Keys"), () => {
				erpnext.healthbuk_api_keys.rotate(frm.doc.company, true);
			})
			.addClass("btn-primary");

		add_copy_button(frm, "public_key", () => frm.doc.public_key);
		add_copy_button(frm, "secret_key", () => get_secret_key(frm));
	},
});
