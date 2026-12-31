// CashBuk: allow setting an optional initial password when creating a User.
frappe.ui.form.on("User", {
	refresh(frm) {
		if (!frm.is_new()) return;
		const field = frm.fields_dict.new_password;
		const anchor = frm.fields_dict.send_welcome_email;
		if (!field) return;

		frm.set_df_property("new_password", "hidden", 0);
		frm.set_df_property("new_password", "depends_on", "");
		frm.set_df_property("new_password", "label", __("Password (Optional)"));
		frm.set_df_property(
			"new_password",
			"description",
			__("Leave blank to send the user a welcome email to set their password.")
		);

		if (anchor && field.$wrapper) {
			field.$wrapper.insertAfter(anchor.$wrapper);
			field.$wrapper.show();
			frm.refresh_field("new_password");
		}
	},

	new_password(frm) {
		if (!frm.is_new()) return;
		if (frm.doc.new_password && frm.doc.send_welcome_email) {
			frm.set_value("send_welcome_email", 0);
		}
	},
});

// Quick-entry modal for creating a User.
frappe.ui.form.UserQuickEntryForm = class UserQuickEntryForm extends frappe.ui.form.QuickEntryForm {
	set_meta_and_mandatory_fields() {
		super.set_meta_and_mandatory_fields();
		if (this.docfields.some((df) => df.fieldname === "new_password")) return;
		const password_df = (this.meta.fields || []).find((df) => df.fieldname === "new_password");
		if (!password_df) return;
		const field = {
			...password_df,
			hidden: 0,
			read_only: 0,
			reqd: 0,
			label: __("Password (Optional)"),
			description: __("Leave blank to send the user a welcome email to set their password."),
		};
		const welcome_idx = this.docfields.findIndex(
			(df) => df.fieldname === "send_welcome_email"
		);
		if (welcome_idx >= 0) {
			this.docfields.splice(welcome_idx + 1, 0, field);
			return;
		}
		const first_name_idx = this.docfields.findIndex((df) => df.fieldname === "first_name");
		if (first_name_idx >= 0) {
			this.docfields.splice(first_name_idx + 1, 0, field);
		} else {
			this.docfields.push(field);
		}
	}

	render_dialog() {
		super.render_dialog();
		if (!this.fields_dict.new_password) return;
		this.set_df_property("new_password", "hidden", 0);
		this.set_df_property("new_password", "label", __("Password (Optional)"));
		this.set_df_property(
			"new_password",
			"description",
			__("Leave blank to send the user a welcome email to set their password.")
		);
	}

	update_doc(data = this.get_values(true)) {
		if (data && data.new_password) {
			data.send_welcome_email = 0;
		}
		return super.update_doc(data);
	}
};
