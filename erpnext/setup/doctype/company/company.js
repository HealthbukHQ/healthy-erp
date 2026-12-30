// Copyright (c) 2015, Frappe Technologies Pvt. Ltd. and Contributors
// License: GNU General Public License v3. See license.txt

frappe.provide("erpnext.company");

// Static filters (is_group / disabled / warehouse_type) live in the fields' link_filters.
const HEALTHBUK_MODULE_OPTIONS = [
	"Accounts",
	"Buying",
	"Selling",
	"Stock",
	"Manufacturing",
	"Projects",
	"Assets",
	"Quality Management",
];

const WAREHOUSE_DEFAULT_FIELDS = [
	"default_warehouse",
	"sample_retention_warehouse",
	"default_in_transit_warehouse",
	"default_warehouse_for_sales_return",
	"default_wip_warehouse",
	"default_fg_warehouse",
	"default_scrap_warehouse",
];

frappe.ui.form.on("Company", {
	onload: function (frm) {
		if (frm.doc.__islocal && frm.doc.parent_company) {
			frappe.db.get_value("Company", frm.doc.parent_company, "is_group", (r) => {
				if (!r.is_group) {
					frm.set_value("parent_company", "");
				}
			});
		}
		if (!frm.doc.__islocal) {
			frm.call("check_if_transactions_exist").then((r) => {
				frm.toggle_enable("default_currency", !r.message);
			});
		}
		if (frappe.boot && frappe.boot.healthbuk_can_manage_modules === false) {
			frm.set_df_property("enabled_modules", "read_only", 1);
			frm.set_df_property("facility_admin_name", "read_only", 1);
			frm.set_df_property("facility_admin_email", "read_only", 1);
			frm.set_df_property("facility_admin_password", "read_only", 1);
		}
		erpnext.company.apply_facility_user_limit_permissions(frm);
		erpnext.company.apply_healthbuk_integration_permissions(frm);
		if (frm.doc.__islocal) {
			frm.set_value("reporting_currency", "");
		}
	},
	setup: function (frm) {
		frm.__rename_queue = "long";

		frm.set_query("module_name", "enabled_modules", function () {
			return {
				filters: {
					name: ["in", HEALTHBUK_MODULE_OPTIONS],
				},
			};
		});

		frm.set_query("parent_company", function () {
			return {
				filters: { is_group: 1 },
			};
		});

		frm.set_query("default_selling_terms", function () {
			return { filters: { selling: 1, disabled: 0 } };
		});

		frm.set_query("default_sales_contact", function (doc) {
			return {
				query: "frappe.contacts.doctype.contact.contact.contact_query",
				filters: { link_doctype: "Company", link_name: doc.name },
			};
		});

		frm.set_query("default_buying_terms", function () {
			return { filters: { buying: 1, disabled: 0 } };
		});

		WAREHOUSE_DEFAULT_FIELDS.forEach((fieldname) => {
			frm.set_query(fieldname, function (doc) {
				return { filters: { company: doc.name } };
			});
		});

		["default_wip_warehouse", "default_fg_warehouse", "default_scrap_warehouse"].forEach((fieldname) => {
			frm.set_query(fieldname, function (doc) {
				return {
					filters: {
						company: doc.name,
						is_group: 0,
					},
				};
			});
		});

		frm.set_query("default_letter_head", function () {
			return {
				filters: {
					letter_head_for: "DocType",
				},
			};
		});

		frm.set_query("default_letter_head_report", function () {
			return {
				filters: {
					letter_head_for: "Report",
				},
			};
		});
	},

	company_name: function (frm) {
		if (frm.doc.__islocal) {
			// add missing " " arg in split method
			let parts = frm.doc.company_name.split(" ");
			let abbr = $.map(parts, function (p) {
				return p ? p.substr(0, 1) : null;
			}).join("");
			frm.set_value("abbr", abbr);
		}
		erpnext.company.maybe_prefill_integration_email(frm);
	},

	parent_company: function (frm) {
		var bool = frm.doc.parent_company ? true : false;
		frm.set_value("create_chart_of_accounts_based_on", bool ? "Existing Company" : "");
		frm.set_value("existing_company", bool ? frm.doc.parent_company : "");
		disbale_coa_fields(frm, bool);
	},

	date_of_commencement: function (frm) {
		if (frm.doc.date_of_commencement < frm.doc.date_of_incorporation) {
			frappe.throw(__("Date of Commencement should be greater than Date of Incorporation"));
		}
		if (!frm.doc.date_of_commencement) {
			frm.doc.date_of_incorporation = "";
		}
	},

	refresh: function (frm) {
		erpnext.company.setup_queries(frm);

		frm.toggle_display("address_html", !frm.is_new());

		if (!frm.is_new()) {
			frm.doc.abbr && frm.set_df_property("abbr", "read_only", 1);
			disbale_coa_fields(frm);
			frappe.contacts.render_address_and_contact(frm);

			if (frappe.perm.has_perm("Cost Center", 0, "read")) {
				frm.add_custom_button(
					__("Cost Centers"),
					function () {
						frappe.set_route("Tree", "Cost Center", { company: frm.doc.name });
					},
					__("View")
				);
			}

			if (frappe.perm.has_perm("Account", 0, "read")) {
				frm.add_custom_button(
					__("Chart of Accounts"),
					function () {
						frappe.set_route("Tree", "Account", { company: frm.doc.name });
					},
					__("View")
				);
			}

			if (frappe.perm.has_perm("Sales Taxes and Charges Template", 0, "read")) {
				frm.add_custom_button(
					__("Sales Tax Template"),
					function () {
						frappe.set_route("List", "Sales Taxes and Charges Template", {
							company: frm.doc.name,
						});
					},
					__("View")
				);
			}

			if (frappe.perm.has_perm("Purchase Taxes and Charges Template", 0, "read")) {
				frm.add_custom_button(
					__("Purchase Tax Template"),
					function () {
						frappe.set_route("List", "Purchase Taxes and Charges Template", {
							company: frm.doc.name,
						});
					},
					__("View")
				);
			}

			if (frm.has_perm("write")) {
				frm.add_custom_button(
					__("Create Tax Template"),
					function () {
						frm.trigger("make_default_tax_template");
					},
					__("Manage")
				);
			}

			if (frappe.user.has_role("System Manager")) {
				if (frm.has_perm("write")) {
					frm.add_custom_button(
						__("Delete Transactions"),
						function () {
							frm.trigger("delete_company_transactions");
						},
						__("Manage")
					);
				}
			}
		}

		if (frm.doc.__islocal) {
			frm.set_value("reporting_currency", "");
		}

		erpnext.company.setup_healthbuk_integration(frm);
		erpnext.company.apply_facility_user_limit_permissions(frm);
		erpnext.company.set_chart_of_accounts_options(frm);
	},

	enable_user_limit: function (frm) {
		if (frm.doc.enable_user_limit) {
			if (!frm.doc.max_users || frm.doc.max_users < 1) {
				frm.set_value("max_users", 1);
			}
		} else {
			frm.set_value("max_users", 0);
		}
		erpnext.company.apply_facility_user_limit_permissions(frm);
	},

	integration_enabled: function (frm) {
		erpnext.company.setup_healthbuk_integration(frm);
		erpnext.company.maybe_prefill_integration_email(frm);
	},

	integration_email: function (frm) {
		if ((frm.doc.integration_email || "").trim() !== frm.__healthbuk_auto_email) {
			frm.__healthbuk_auto_email = null;
		}
	},

	make_default_tax_template: function (frm) {
		frm.call({
			method: "create_default_tax_template",
			doc: frm.doc,
			freeze: true,
			callback: function () {
				frappe.msgprint(__("Default tax templates for sales, purchase and items are created."));
			},
		});
	},

	country: function (frm) {
		erpnext.company.set_chart_of_accounts_options(frm);
	},

	delete_company_transactions: function (frm) {
		frappe.call({
			method: "erpnext.setup.doctype.transaction_deletion_record.transaction_deletion_record.is_deletion_doc_running",
			type: "GET",
			args: {
				company: frm.doc.name,
			},
			freeze: true,
			callback: function (r) {
				if (!r.exc) {
					var d = frappe.prompt(
						{
							fieldtype: "Data",
							fieldname: "company_name",
							label: __("Please enter the company name to confirm"),
							reqd: 1,
							description: __(
								"Please make sure you really want to delete all the transactions for {0}. Your master data will remain as it is. Naming series counters will not be reset. This action cannot be undone.",
								[frappe.utils.bold(frm.doc.name)]
							),
						},
						function (data) {
							if (data.company_name !== frm.doc.name) {
								frappe.msgprint(__("Company name does not match"));
								return;
							}
							frappe.call({
								method: "erpnext.setup.doctype.company.company.create_transaction_deletion_request",
								args: {
									company: data.company_name,
								},
								freeze: true,
								callback: function (r, rt) {},
								onerror: function () {
									frappe.msgprint(__("Wrong Password"));
								},
							});
						},
						__("Delete all the Transactions for {0}", [frappe.utils.bold(frm.doc.name)]),
						__("Delete")
					);
					d.get_primary_btn().addClass("btn-danger");
				}
			},
		});
	},
});

erpnext.company.healthbuk_integration_fields = [
	"integration_enabled",
	"integration_email",
	"integration_user",
	"integration_public_key",
	"integration_secret_key",
];

erpnext.company.can_manage_healthbuk_integration = function () {
	return !(frappe.boot && frappe.boot.healthbuk_can_manage_modules === false);
};

erpnext.company.apply_facility_user_limit_permissions = function (frm) {
	const canManage = erpnext.company.can_manage_healthbuk_integration();
	if (!canManage) {
		frm.toggle_display("is_platform_facility", false);
		frm.toggle_display(
			["section_break_user_limit", "enable_user_limit", "max_users"],
			false
		);
		return;
	}
	frm.toggle_display("is_platform_facility", true);
	frm.toggle_display(["section_break_user_limit", "enable_user_limit", "max_users"], true);
	frm.set_df_property("enable_user_limit", "read_only", 0);
	frm.set_df_property("max_users", "read_only", frm.doc.enable_user_limit ? 0 : 1);
};

erpnext.company.apply_healthbuk_integration_permissions = function (frm) {
	if (erpnext.company.can_manage_healthbuk_integration()) {
		return;
	}
	erpnext.company.healthbuk_integration_fields.forEach((fieldname) => {
		if (frm.fields_dict[fieldname]) {
			frm.set_df_property(fieldname, "read_only", 1);
		}
	});
};

erpnext.company.maybe_prefill_integration_email = function (frm) {
	if (!erpnext.company.can_manage_healthbuk_integration()) {
		return;
	}
	if (frm.doc.integration_enabled !== "Yes") {
		return;
	}
	const company_name = (frm.doc.company_name || "").trim();
	if (!company_name) {
		return;
	}
	const current = (frm.doc.integration_email || "").trim();
	if (current && current !== frm.__healthbuk_auto_email) {
		return;
	}
	if (frm.__healthbuk_email_request_for === company_name) {
		return;
	}
	frm.__healthbuk_email_request_for = company_name;
	const requested_for = company_name;
	frappe
		.xcall(
			"erpnext.healthbuk_integration.suggest_integration_email",
			{ company_name: requested_for },
			"POST"
		)
		.then((email) => {
			if (!email || frm.doc.integration_enabled !== "Yes") {
				return;
			}
			if (
				frm.__healthbuk_email_request_for !== requested_for ||
				(frm.doc.company_name || "").trim() !== requested_for
			) {
				return;
			}
			const latest = (frm.doc.integration_email || "").trim();
			if (!latest || latest === frm.__healthbuk_auto_email) {
				frm.set_value("integration_email", email);
				frm.__healthbuk_auto_email = email;
			}
		})
		.catch(() => {})
		.finally(() => {
			if (frm.__healthbuk_email_request_for === requested_for) {
				delete frm.__healthbuk_email_request_for;
			}
		});
};

erpnext.company.copy_integration_value = function (value) {
	if (!value) {
		frappe.show_alert({
			message: __("Nothing to copy."),
			indicator: "orange",
		});
		return;
	}
	// Frappe's helper already shows the "Copied to clipboard." alert.
	frappe.utils.copy_to_clipboard(value);
};

erpnext.company.fetch_integration_credentials = function (frm) {
	return frappe.xcall(
		"erpnext.healthbuk_integration.get_integration_credentials",
		{ company: frm.doc.name },
		"POST"
	);
};

erpnext.company.setup_healthbuk_integration = function (frm) {
	if (!frm.fields_dict || !frm.fields_dict.integration_enabled) {
		return;
	}
	erpnext.company.apply_healthbuk_integration_permissions(frm);

	const canManage = erpnext.company.can_manage_healthbuk_integration();
	const canView = canManage || frappe.user.has_role("Facility Admin");
	if (!canView) {
		frm.toggle_display(
			["section_break_healthbuk_integration"].concat(
				erpnext.company.healthbuk_integration_fields
			),
			false
		);
		erpnext.company.sync_healthbuk_rotate_button(frm);
		return;
	}

	erpnext.company.ensure_healthbuk_integration_action_styles();
	const field = frm.fields_dict.integration_enabled;
	const $controlWrapper = field.$wrapper.find(".control-input-wrapper");
	let $group = $controlWrapper.find(".healthbuk-integration-radio");
	if (!$group.length) {
		const groupName =
			"healthbuk-integration-enabled-" +
			String(frm.doc.name || "new").replace(/[^a-zA-Z0-9_-]/g, "_");
		$group = $('<div class="healthbuk-integration-radio"></div>');
		["No", "Yes"].forEach((value) => {
			const id = `${groupName}-${value.toLowerCase()}`;
			const $label = $(
				`<label class="radio-inline" for="${id}"><input type="radio" id="${id}" name="${groupName}" value="${value}"><span>${__(
					value
				)}</span></label>`
			);
			$group.append($label);
		});
		$controlWrapper.append($group);
		$group.on("change", 'input[type="radio"]', function () {
			const value = $(this).val();
			if (frm.doc.integration_enabled !== value) {
				frm.set_value("integration_enabled", value);
			}
		});
	}
	field.$wrapper.find(".control-input").hide();
	field.$wrapper.find(".control-value").hide();
	$group.find('input[type="radio"]').each(function () {
		const $radio = $(this);
		const checked = (frm.doc.integration_enabled || "No") === $radio.val();
		$radio
			.prop("checked", checked)
			.prop("disabled", !canManage || !!field.df.read_only);
	});

	erpnext.company.setup_healthbuk_integration_actions(frm);
	erpnext.company.sync_healthbuk_rotate_button(frm);
};

erpnext.company.ensure_healthbuk_integration_action_styles = function () {
	if (document.getElementById("healthbuk-integration-actions-style")) {
		return;
	}
	$(`<style id="healthbuk-integration-actions-style">
		.healthbuk-has-actions .control-input-wrapper { position: relative; }
		.healthbuk-field-actions {
			position: absolute;
			top: 3px;
			right: 6px;
			display: flex;
			gap: 2px;
			z-index: 2;
		}
		.healthbuk-field-actions .btn {
			background: transparent;
			border: 0;
			padding: 3px 5px;
			line-height: 1;
			color: var(--text-muted, #6c757d);
		}
		.healthbuk-field-actions .btn:hover {
			background: var(--control-bg, #f4f5f6);
			color: var(--text-color, #1f272e);
		}
		.healthbuk-has-actions .control-input input,
		.healthbuk-has-actions .control-value { padding-right: 38px !important; }
		.healthbuk-has-two-actions .control-input input,
		.healthbuk-has-two-actions .control-value { padding-right: 66px !important; }
		.healthbuk-integration-radio {
			display: flex;
			align-items: center;
			gap: 24px;
			min-height: 28px;
			margin-top: 4px;
		}
		.healthbuk-integration-radio label.radio-inline {
			display: inline-flex;
			align-items: center;
			gap: 8px;
			margin: 0;
			padding: 0;
			font-weight: 400;
			line-height: 1.4;
			cursor: pointer;
		}
		.healthbuk-integration-radio input[type="radio"] {
			flex: 0 0 auto;
			width: 16px;
			height: 16px;
			margin: 0;
			accent-color: var(--primary, #7e57c2);
		}
	</style>`).appendTo("head");
};

erpnext.company.setup_healthbuk_integration_actions = function (frm) {
	const secretField = frm.fields_dict.integration_secret_key;
	if (!secretField || !secretField.$wrapper) {
		return;
	}
	erpnext.company.ensure_healthbuk_integration_action_styles();
	secretField.$wrapper.find(".healthbuk-integration-actions").remove();

	const handle_action = function (action) {
		if (action === "copy-email") {
			erpnext.company.copy_integration_value(frm.doc.integration_email);
		} else if (action === "copy-public-key") {
			erpnext.company.copy_integration_value(frm.doc.integration_public_key);
		} else if (action === "show-secret-key" || action === "copy-secret-key") {
			erpnext.company
				.fetch_integration_credentials(frm)
				.then((data) => {
					const secret = data && data.integration_secret_key;
					if (action === "copy-secret-key") {
						erpnext.company.copy_integration_value(secret);
						return;
					}
					if (!secret) {
						erpnext.company.copy_integration_value(secret);
						return;
					}
					frappe.msgprint({
						title: __("Integration Secret Key"),
						indicator: "orange",
						message: `<div style="word-break: break-all;"><code>${frappe.utils.escape_html(
							secret
						)}</code></div>`,
					});
				})
				.catch(() => {
					frappe.show_alert({
						message: __("Could not load integration credentials."),
						indicator: "red",
					});
				});
		}
	};

	const add_field_action = function (fieldname, action, icon, label) {
		const field = frm.fields_dict[fieldname];
		if (!field || !field.$wrapper) {
			return;
		}
		const $wrapper = field.$wrapper;
		let $actions = $wrapper.find(".healthbuk-field-actions");
		if (!$actions.length) {
			$actions = $(
				`<div class="healthbuk-field-actions" data-fieldname="${frappe.utils.escape_html(
					fieldname
				)}"></div>`
			);
			$wrapper.find(".control-input-wrapper").first().append($actions);
			$wrapper.addClass("healthbuk-has-actions");
		}
		let $button = $actions.find(`button[data-action="${action}"]`);
		if (!$button.length) {
			$button = $(
				`<button type="button" class="btn" data-action="${frappe.utils.escape_html(
					action
				)}" title="${frappe.utils.escape_html(label)}" aria-label="${frappe.utils.escape_html(
					label
				)}">${frappe.utils.icon(icon, "sm")}</button>`
			);
			$button.on("click", function (event) {
				event.preventDefault();
				handle_action(action);
			});
			$actions.append($button);
			$wrapper.toggleClass("healthbuk-has-two-actions", $actions.children().length > 1);
		}
	};

	add_field_action("integration_email", "copy-email", "copy", __("Copy Email"));
	add_field_action(
		"integration_public_key",
		"copy-public-key",
		"copy",
		__("Copy Public Key")
	);
	add_field_action(
		"integration_secret_key",
		"show-secret-key",
		"eye",
		__("Show Secret Key")
	);
	add_field_action(
		"integration_secret_key",
		"copy-secret-key",
		"copy",
		__("Copy Secret Key")
	);

	let $note = secretField.$wrapper.find(".healthbuk-integration-note");
	if (!$note.length) {
		$note = $(`
			<p class="healthbuk-integration-note text-muted small" style="margin-top: 6px;">
				${frappe.utils.escape_html(
					__(
						"Use these details to connect CashBuk apps to this facility. Only the CashBuk superadmin can change them."
					)
				)}
			</p>
		`);
		secretField.$wrapper.append($note);
	}
	const hasCredentials =
		!frm.is_new() &&
		frm.doc.integration_enabled === "Yes" &&
		!!frm.doc.integration_user;
	[
		"integration_email",
		"integration_public_key",
		"integration_secret_key",
	].forEach((fieldname) => {
		const field = frm.fields_dict[fieldname];
		if (field && field.$wrapper) {
			field.$wrapper.find(".healthbuk-field-actions").toggle(hasCredentials);
		}
	});
	$note.toggle(hasCredentials);
};

erpnext.company.sync_healthbuk_rotate_button = function (frm) {
	const label = __("Rotate Keys");
	if (frm.custom_buttons && frm.custom_buttons[label]) {
		frm.remove_custom_button(label);
	}
	if (!erpnext.company.can_manage_healthbuk_integration()) {
		return;
	}
	if (
		frm.is_new() ||
		frm.doc.integration_enabled !== "Yes" ||
		!frm.doc.integration_user ||
		!frm.add_custom_button
	) {
		return;
	}
	frm.add_custom_button(label, function () {
		frappe.confirm(
			__(
				"Rotate the integration keys? Existing apps will stop connecting until their keys are updated."
			),
			function () {
				frappe.call({
					method: "erpnext.healthbuk_integration.rotate_integration_credentials",
					type: "POST",
					args: { company: frm.doc.name },
					freeze: true,
					freeze_message: __("Rotating integration keys..."),
					callback: function (r) {
						if (r.exc || !r.message) {
							return;
						}
						const apiKey = r.message.api_key || "";
						const apiSecret = r.message.api_secret || "";
						frm.doc.integration_public_key = apiKey;
						frm.doc.integration_secret_key = "*".repeat(apiSecret.length);
						frm.refresh_field("integration_public_key");
						frm.refresh_field("integration_secret_key");
						frappe.show_alert({
							message: __("Integration keys rotated."),
							indicator: "green",
						});
					},
				});
			},
			null,
			__("Rotate Keys"),
			__("Cancel")
		);
	});
};

erpnext.company.set_chart_of_accounts_options = function (frm) {
	var selected_value = frm.doc.chart_of_accounts;
	if (frm.doc.country) {
		return frappe.call({
			method: "erpnext.accounts.doctype.account.chart_of_accounts.chart_of_accounts.get_charts_for_country",
			type: "GET",
			args: {
				country: frm.doc.country,
				with_standard: true,
			},
			callback: function (r) {
				if (!r.exc) {
					set_field_options("chart_of_accounts", [""].concat(r.message).join("\n"));
					if (r.message.includes(selected_value))
						frm.set_value("chart_of_accounts", selected_value);
				}
			},
		});
	}
};

erpnext.company.setup_queries = function (frm) {
	["cost_center", "round_off_cost_center", "depreciation_cost_center"].forEach((fieldname) => {
		erpnext.company.set_custom_query(frm, [fieldname, {}]);
	});

	erpnext.company.get_purpose_options().then((purposes) => {
		purposes.forEach((purpose) => {
			erpnext.company.set_custom_query(frm, [purpose.fieldname, purpose.filters]);
		});
	});
};

erpnext.company.get_purpose_options = function () {
	if (!erpnext.company.purpose_options) {
		erpnext.company.purpose_options = frappe.xcall(
			"erpnext.accounts.default_accounts.get_purpose_options",
			null,
			"GET"
		);
	}
	return erpnext.company.purpose_options;
};

erpnext.company.set_custom_query = function (frm, v) {
	var filters = {
		company: frm.doc.name,
		is_group: 0,
	};

	for (var key in v[1]) {
		filters[key] = v[1][key];
	}

	frm.set_query(v[0], function () {
		return {
			filters: filters,
		};
	});
};

var disbale_coa_fields = function (frm, bool = true) {
	frm.set_df_property("create_chart_of_accounts_based_on", "read_only", bool);
	frm.set_df_property("chart_of_accounts", "read_only", bool);
	frm.set_df_property("existing_company", "read_only", bool);
};
