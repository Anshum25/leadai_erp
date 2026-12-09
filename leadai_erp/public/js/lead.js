frappe.ui.form.on("Lead", {
	refresh(frm) {
		if (frm.is_new()) return;
		if (frm.doc.leadai_map) {
			frm.add_custom_button(__("Open map"), () => window.open(frm.doc.leadai_map, "_blank", "noopener"), __("LeadAI"));
		}
		if (frm.doc.leadai_company) {
			frm.add_custom_button(__("LeadAI company"), () => frappe.set_route("Form", "LeadAI Company", frm.doc.leadai_company), __("LeadAI"));
		}
		frm.add_custom_button(__("Log call result"), () => {
			const d = new frappe.ui.Dialog({
				title: __("Call result"),
				fields: [
					{
						fieldname: "result",
						fieldtype: "Select",
						label: __("What happened?"),
						reqd: 1,
						options: "\nConnected - right company\nWrong number\nNot reachable\nSwitched off",
						default: frm.doc.leadai_call_result,
					},
					{ fieldname: "date", fieldtype: "Date", label: __("Call date"), reqd: 1, default: frappe.datetime.get_today() },
				],
				primary_action_label: __("Save"),
				primary_action(v) {
					frm.set_value("leadai_call_result", v.result);
					frm.set_value("leadai_call_date", v.date);
					frm.save().then(() => d.hide());
				},
			});
			d.show();
		}, __("LeadAI"));
	},
});
