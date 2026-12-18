frappe.ui.form.on("Lead", {
	refresh(frm) {
		if (frm.is_new()) return;
		if (frm.doc.leadai_map) {
			frm.add_custom_button(__("Open map"), () => window.open(frm.doc.leadai_map, "_blank", "noopener"), __("LeadAI"));
		}
		if (frm.doc.leadai_company) {
			frm.add_custom_button(__("LeadAI company"), () => frappe.set_route("Form", "LeadAI Company", frm.doc.leadai_company), __("LeadAI"));
		}
		frm.add_custom_button(__("Check size on GST / EPFO"), () => {
			frappe.msgprint({
				title: __("Check company size"),
				message: __(
					"<p><b>GST turnover slab:</b> open <a href='https://services.gst.gov.in/services/searchtp' target='_blank' rel='noopener'>GST taxpayer search</a>, search the company's GSTIN or PAN and copy the <i>Aggregate Turnover</i> slab.</p>" +
					"<p><b>Employees with PF:</b> open <a href='https://unifiedportal-emp.epfindia.gov.in/publicPortal/no-auth/misReport/home/loadEstSearchHome' target='_blank' rel='noopener'>EPFO establishment search</a>, find the company and read the number of employees in its latest payment.</p>" +
					"<p>Enter both in the <b>LeadAI: company size</b> section of this Lead.</p>"
				),
			});
		}, __("LeadAI"));
		frm.add_custom_button(__("Log call result"), () => {
			const numbers = [frm.doc.mobile_no, frm.doc.phone, frm.doc.whatsapp_no].filter(Boolean);
			const d = new frappe.ui.Dialog({
				title: __("Call result"),
				fields: [
					{
						fieldname: "number",
						fieldtype: numbers.length > 1 ? "Select" : "Data",
						label: __("Number called"),
						options: numbers.join("\n"),
						reqd: 1,
						default: frm.doc.leadai_call_number || numbers[0],
					},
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
					frm.set_value({ leadai_call_number: v.number, leadai_call_result: v.result, leadai_call_date: v.date });
					frm.save().then(() => d.hide());
				},
			});
			d.show();
		}, __("LeadAI"));
	},
});
